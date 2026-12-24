"""Every paged protocol reads its last row or raises, whatever the server leaves out."""

from __future__ import annotations

import inspect
import itertools
import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, Literal
from urllib.parse import urlencode

import httpx
import pytest

from honua_admin import AsyncHonuaAdminClient, HonuaAdminClient
from honua_sdk import (
    AsyncHonuaClient,
    HonuaClient,
    HonuaIncompleteResultError,
)
from honua_sdk._portal_models import PortalClientConfig
from honua_sdk.async_portal import AsyncHonuaPortalClient
from honua_sdk.portal import HonuaPortalClient
from honua_sdk.protocols import ODataQuery

pytestmark = pytest.mark.anyio

BASE_URL = "https://example.test"
ROW_COUNT = 10
ALL_IDS = list(range(1, ROW_COUNT + 1))
REPEATED_KEYS = [("tag", "a"), ("tag", "b")]
Links = Literal["none", "every page", "first page only", "same link"]


@dataclass(frozen=True)
class Page:
    """The rows of one response and where the server says the next ones are."""

    ids: list[int]
    next_offset: int | None
    more: bool
    total: int | None
    request: httpx.Request

    @property
    def next_href(self) -> str:
        return f"{self.request.url.path}?{urlencode([('cursor', self.next_offset), *REPEATED_KEYS])}"


def _feature_collection(page: Page) -> dict[str, Any]:
    payload: dict[str, Any] = {"features": [{"id": object_id} for object_id in page.ids]}
    if page.next_offset is not None:
        payload["links"] = [{"rel": "next", "href": page.next_href}]
    if page.total is not None:
        payload["numberMatched"] = page.total
    return payload


def _posted_search(page: Page) -> dict[str, Any]:
    payload = _feature_collection(page)
    if page.next_offset is not None:
        body = {"cursor": page.next_offset}
        payload["links"] = [
            {"rel": "next", "href": page.next_href, "method": "POST", "body": body, "merge": True}
        ]
    return payload


def _odata(page: Page) -> dict[str, Any]:
    payload: dict[str, Any] = {"value": [{"LayerId": 0, "Id": object_id, "ObjectId": object_id} for object_id in page.ids]}
    if page.next_offset is not None:
        payload["@odata.nextLink"] = page.next_href
    if page.total is not None:
        payload["@odata.count"] = page.total
    return payload


def _geoservices(page: Page) -> dict[str, Any]:
    features = [{"attributes": {"OBJECTID": object_id}} for object_id in page.ids]
    return {"objectIdFieldName": "OBJECTID", "features": features, "exceededTransferLimit": page.more}


def _portal(page: Page) -> dict[str, Any]:
    start = -1 if page.next_offset is None else page.next_offset + 1
    payload: dict[str, Any] = {"results": [{"id": str(object_id)} for object_id in page.ids], "nextStart": start}
    return payload if page.total is None else {**payload, "total": page.total}


def _admin(row_of: Callable[[int], dict[str, Any]]) -> Callable[[Page], dict[str, Any]]:
    def encode(page: Page) -> dict[str, Any]:
        number = int(page.request.url.params["page"])
        items = [row_of(object_id) for object_id in page.ids]
        return {"data": {"items": items, "page": number, "page_size": 3, "total": page.total}}

    return encode


def _published_layer(layer_id: int) -> dict[str, Any]:
    return {
        "storage_layer_id": layer_id,
        "layer_name": "parks",
        "schema": "public",
        "table": "parks",
        "description": None,
        "geometry_type": "Point",
        "srid": 4326,
        "primary_key": "id",
        "field_count": 1,
        "enabled": True,
        "service_name": "city",
    }


@dataclass(frozen=True)
class Protocol:
    name: str
    read: Callable[[Any], Any]
    id_of: Callable[[Any], int]
    encode: Callable[[Page], dict[str, Any]]
    clients: tuple[Any, Any] = (HonuaClient, AsyncHonuaClient)
    offset_param: str = "offset"
    count_param: str = "limit"
    first_offset: int = 0

    def offset_of(self, window: dict[str, Any]) -> int:
        if self.offset_param == "page":
            return (int(window["page"]) - 1) * 3
        return int(window.get("cursor", window.get(self.offset_param, self.first_offset))) - (
            0 if "cursor" in window else self.first_offset
        )


OGC_FEATURES = Protocol(
    "ogc-features",
    lambda client: client.ogc_features().collection("parcels").items_all(page_size=5),
    lambda feature: feature["id"],
    _feature_collection,
)
STAC_ITEMS = Protocol(
    "stac-items",
    lambda client: client.stac().items_all("scenes", page_size=5),
    lambda item: item["id"],
    _feature_collection,
)
STAC_SEARCH = Protocol(
    "stac-search",
    lambda client: client.stac().search_items(params={"bbox": "0,0,1,1"}, page_size=5),
    lambda item: item["id"],
    _feature_collection,
)
STAC_POSTED_SEARCH = Protocol(
    "stac-posted-search",
    lambda client: client.stac().search_items(json_body={"collections": ["scenes"]}, page_size=5),
    lambda item: item["id"],
    _posted_search,
)
OGC_RECORDS = Protocol(
    "ogc-records",
    lambda client: client.ogc_records().collection("catalog").records_all(page_size=5),
    lambda record: record["id"],
    _feature_collection,
)
ODATA_FEATURES = Protocol(
    "odata-features",
    lambda client: client.odata().features_all(layer_id=0, page_size=5),
    lambda row: row["ObjectId"],
    _odata,
    offset_param="$skip",
    count_param="$top",
)
ODATA_LAYERS = Protocol(
    "odata-layers",
    lambda client: client.odata().layers_all(page_size=5),
    lambda row: row["Id"],
    _odata,
    offset_param="$skip",
    count_param="$top",
)
GEOSERVICES = Protocol(
    "geoservices",
    lambda client: client.feature_server("parks").query_all(0, page_size=5),
    lambda feature: feature.attributes["OBJECTID"],
    _geoservices,
    offset_param="resultOffset",
    count_param="resultRecordCount",
)
PORTAL = Protocol(
    "portal",
    lambda client: client.search_all("parks", page_size=5),
    lambda item: int(item.id),
    _portal,
    clients=(HonuaPortalClient, AsyncHonuaPortalClient),
    offset_param="start",
    count_param="num",
    first_offset=1,
)
ADMIN_SERVICES = Protocol(
    "admin-services",
    lambda client: client.services.list(),
    lambda service: int(service.service_name),
    _admin(lambda object_id: {"service_name": str(object_id), "description": None, "layer_count": 1}),
    clients=(HonuaAdminClient, AsyncHonuaAdminClient),
    offset_param="page",
    count_param="pageSize",
)
ADMIN_LAYERS = Protocol(
    "admin-layers",
    lambda client: client.layers.list("main"),
    lambda layer: layer.storage_layer_id,
    _admin(_published_layer),
    clients=(HonuaAdminClient, AsyncHonuaAdminClient),
    offset_param="page",
    count_param="pageSize",
)
LINKED = (OGC_FEATURES, STAC_ITEMS, STAC_SEARCH, STAC_POSTED_SEARCH, OGC_RECORDS, ODATA_FEATURES, ODATA_LAYERS)
BY_OFFSET = (*LINKED, GEOSERVICES)
EVERY_PROTOCOL = (*BY_OFFSET, PORTAL, ADMIN_SERVICES, ADMIN_LAYERS)


class PagedServer:
    """Serve ten rows, at most ``cap`` at a time, and say only what the scenario allows about the rest."""

    def __init__(self, protocol: Protocol, *, cap: int, links: Links, counts: bool, readable: int = ROW_COUNT) -> None:
        self.protocol = protocol
        self.cap = cap
        self.links = links
        self.counts = counts
        self.readable = readable
        self.linked_requests: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        window: dict[str, Any] = dict(request.url.params)
        if request.method == "POST":
            window.update(json.loads(request.content))
        if "cursor" in window:
            self.linked_requests.append(request)
        start = self.protocol.offset_of(window)
        requested = int(window.get(self.protocol.count_param, self.cap))
        stop = min(start + min(requested, self.cap), self.readable)
        more = stop < ROW_COUNT
        page = Page(
            ids=ALL_IDS[start:stop],
            next_offset=self._next_offset(start, stop) if more else None,
            more=more,
            total=ROW_COUNT if self.counts else None,
            request=request,
        )
        return httpx.Response(200, json=self.protocol.encode(page))

    def _next_offset(self, start: int, stop: int) -> int | None:
        if self.links == "same link":
            return self.cap
        if self.links == "every page" or (self.links == "first page only" and start == 0):
            return stop
        return None


async def _rows(result: Any) -> list[Any]:
    if inspect.isawaitable(result):
        return list(await result)
    if hasattr(result, "__aiter__"):
        return [row async for row in result]
    return list(result)


async def _read_ids(server: PagedServer, *, asynchronous: bool) -> list[int]:
    return await _read_from(server.protocol, server.handle, asynchronous=asynchronous)


async def _read_from(protocol: Protocol, answer: Callable[[httpx.Request], httpx.Response], *, asynchronous: bool) -> list[int]:
    options: dict[str, Any] = {"transport": httpx.MockTransport(answer)}
    if protocol is PORTAL:
        options = {"config": PortalClientConfig(**options)}
    if asynchronous:
        async with protocol.clients[1](BASE_URL, **options) as client:
            rows = await _rows(protocol.read(client))
    else:
        with protocol.clients[0](BASE_URL, **options) as client:
            rows = await _rows(protocol.read(client))
    return [protocol.id_of(row) for row in rows]


@dataclass(frozen=True)
class Scenario:
    """A way for a server to answer, and whether the client can still reach the last row."""

    name: str
    protocols: tuple[Protocol, ...]
    links: Links
    counts: bool
    cap: int
    complete: bool
    readable: int = ROW_COUNT


SCENARIOS = (
    Scenario("short pages with a match count", tuple(p for p in EVERY_PROTOCOL if p is not PORTAL), "none", True, 3, True),
    Scenario("full pages with no links and no count", BY_OFFSET, "none", False, 5, True),
    Scenario("short pages with no links and no count", (ODATA_FEATURES, ODATA_LAYERS), "none", False, 3, True),
    Scenario("a link on every page", (*LINKED, PORTAL), "every page", False, 3, True),
    Scenario("a missing link below the match count", (*LINKED[:5], PORTAL), "first page only", True, 3, False),
    Scenario("a repeated link", (*LINKED, PORTAL), "same link", False, 3, False),
    Scenario("rows missing from the match count", (*LINKED, ADMIN_SERVICES, ADMIN_LAYERS), "none", True, 3, False, 6),
)
CASES = [
    pytest.param(scenario, protocol, id=f"{scenario.name}-{protocol.name}")
    for scenario in SCENARIOS
    for protocol in scenario.protocols
]


@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize(("scenario", "protocol"), CASES)
async def test_read_reaches_the_last_row_or_raises(scenario: Scenario, protocol: Protocol, asynchronous: bool) -> None:
    server = PagedServer(
        protocol, cap=scenario.cap, links=scenario.links, counts=scenario.counts, readable=scenario.readable
    )
    if not scenario.complete:
        with pytest.raises(HonuaIncompleteResultError):
            await _read_ids(server, asynchronous=asynchronous)
        return
    assert await _read_ids(server, asynchronous=asynchronous) == ALL_IDS
    for request in server.linked_requests:
        assert [pair for pair in request.url.params.multi_items() if pair[0] == "tag"] == REPEATED_KEYS


@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
async def test_odata_links_that_end_at_the_requested_count_do_not_end_the_read(asynchronous: bool) -> None:
    page_cap, row_count = 3, 12

    def answer(request: httpx.Request) -> httpx.Response:
        skip, top = (int(request.url.params[name]) for name in ("$skip", "$top"))
        stop = min(skip + min(top, page_cap), row_count)
        payload: dict[str, Any] = {"value": [{"ObjectId": row} for row in range(skip, stop)]}
        unread = skip + top - stop
        if unread > 0 and stop < row_count:
            payload["@odata.nextLink"] = f"{BASE_URL}{request.url.path}?$skip={stop}&$top={unread}"
        return httpx.Response(200, json=payload)

    assert await _read_from(ODATA_FEATURES, answer, asynchronous=asynchronous) == list(range(row_count))


@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
async def test_stac_reads_a_full_last_page_once_when_the_server_ignores_offsets(asynchronous: bool) -> None:
    page = {
        "features": [{"id": item_id} for item_id in range(5)],
        "links": [{"rel": "self", "href": f"{BASE_URL}/stac/collections/scenes/items"}],
    }

    ids = await _read_from(STAC_ITEMS, lambda _: httpx.Response(200, json=page), asynchronous=asynchronous)

    assert ids == list(range(5))


@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
async def test_odata_rows_of_two_layers_may_share_object_ids(asynchronous: bool) -> None:
    rows = [{"ObjectId": object_id, "Name": f"{layer}-{object_id}"} for layer in "ab" for object_id in range(5)]

    def answer(request: httpx.Request) -> httpx.Response:
        skip, top = (int(request.url.params[name]) for name in ("$skip", "$top"))
        return httpx.Response(200, json={"value": rows[skip : skip + top]})

    assert await _read_from(ODATA_FEATURES, answer, asynchronous=asynchronous) == [*range(5), *range(5)]


@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("read", ["features_all", "layers_all"])
@pytest.mark.parametrize("counts", [False, True], ids=["no count", "count"])
async def test_odata_read_starts_at_the_skip_of_the_query(read: str, *, counts: bool, asynchronous: bool) -> None:
    protocol = replace(
        ODATA_FEATURES,
        read=lambda client: getattr(client.odata(), read)(query=ODataQuery(skip=4), page_size=3),
        id_of=lambda row: row["Id"],
    )
    server = PagedServer(protocol, cap=3, links="none", counts=counts)
    assert await _read_ids(server, asynchronous=asynchronous) == ALL_IDS[4:]


@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize(
    ("options", "row_count"),
    [
        ({"query": ODataQuery(top=4)}, 4),
        ({"query": ODataQuery(top=4), "limit": 2}, 2),
        ({"query": ODataQuery(top=4), "limit": 7}, 4),
        ({"query": ODataQuery(top=4), "extra_params": {"$top": 7}}, 7),
        ({"extra_params": {"$top": "4"}}, 4),
        ({"query": ODataQuery(top=0)}, 0),
    ],
)
async def test_odata_read_stops_at_the_top_of_the_query(
    options: dict[str, Any], row_count: int, *, asynchronous: bool
) -> None:
    reads: tuple[Callable[[Any], Any], ...] = (
        lambda client: client.odata().features_all(page_size=3, **options),
        lambda client: client.odata().layers_all(page_size=3, **options),
    )
    for read in reads:
        protocol = replace(ODATA_FEATURES, read=read, id_of=lambda row: row["Id"])
        server = PagedServer(protocol, cap=3, links="none", counts=True)
        assert await _read_ids(server, asynchronous=asynchronous) == ALL_IDS[:row_count]


@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
async def test_odata_pages_request_no_row_past_the_top_of_the_query(*, asynchronous: bool) -> None:
    requested: list[tuple[int, int]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        skip, top = (int(request.url.params[name]) for name in ("$skip", "$top"))
        requested.append((skip, top))
        return httpx.Response(200, json={"value": [{"Id": row} for row in ALL_IDS[skip : skip + top]]})

    protocol = replace(
        ODATA_FEATURES,
        read=lambda client: client.odata().features_pages(query=ODataQuery(top=4, skip=1), page_size=3),
        id_of=lambda page: len(page["value"]),
    )
    assert await _read_from(protocol, answer, asynchronous=asynchronous) == [3, 1]
    assert requested == [(1, 3), (4, 1)]


@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
async def test_odata_skip_parameter_wins_over_the_query(*, asynchronous: bool) -> None:
    protocol = replace(
        ODATA_FEATURES,
        read=lambda client: client.odata().features_all(
            query=ODataQuery(skip=4), extra_params={"$skip": 6}, page_size=3
        ),
    )
    server = PagedServer(protocol, cap=3, links="none", counts=False)
    assert await _read_ids(server, asynchronous=asynchronous) == ALL_IDS[6:]


NULL_LINKED_ROWS = {
    "with an Id": [{"@odata.id": None, "Id": row} for row in range(5)],
    "without an Id": [{"@odata.id": None, "Name": f"row {row}"} for row in range(5)],
}


@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("rows", NULL_LINKED_ROWS.values(), ids=NULL_LINKED_ROWS)
async def test_odata_pages_repeated_with_null_entity_ids_are_reported(
    rows: list[dict[str, Any]], *, asynchronous: bool
) -> None:
    requests = itertools.count(1)

    def answer(_request: httpx.Request) -> httpx.Response:
        assert next(requests) < 5, "The read followed a page that repeats"
        return httpx.Response(200, json={"value": rows})

    with pytest.raises(HonuaIncompleteResultError, match="previous page again"):
        await _read_from(ODATA_FEATURES, answer, asynchronous=asynchronous)


@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
async def test_odata_rows_with_null_entity_ids_are_all_returned(*, asynchronous: bool) -> None:
    rows = [{"@odata.id": None, "Name": row} for row in range(12)]
    protocol = replace(ODATA_FEATURES, id_of=lambda row: row["Name"])

    def answer(request: httpx.Request) -> httpx.Response:
        skip, top = (int(request.url.params[name]) for name in ("$skip", "$top"))
        return httpx.Response(200, json={"value": rows[skip : skip + top]})

    assert await _read_from(protocol, answer, asynchronous=asynchronous) == list(range(12))


@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
async def test_odata_short_last_page_may_equal_part_of_the_page_before(*, asynchronous: bool) -> None:
    rows = [{"@odata.id": None, "Name": 1}] * 3
    protocol = replace(ODATA_FEATURES, id_of=lambda row: row["Name"])

    def answer(request: httpx.Request) -> httpx.Response:
        skip = int(request.url.params["$skip"])
        return httpx.Response(200, json={"@odata.count": 3, "value": rows[skip : skip + 2]})

    assert await _read_from(protocol, answer, asynchronous=asynchronous) == [1, 1, 1]
