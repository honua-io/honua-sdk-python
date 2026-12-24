"""A success response that is not a usable answer raises, and never looks like an empty result."""

from __future__ import annotations

import inspect
from collections.abc import AsyncIterator, Iterable, Iterator
from typing import Any

import httpx
import pytest

from honua_admin import AsyncHonuaAdminClient, HonuaAdminClient, TransferRequestOptions
from honua_admin.webhooks import AlertChannelType
from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaError, HonuaHttpError, HonuaResponseError
from honua_sdk._responses import check_content, decode_json
from honua_sdk.protocols import (AsyncZarrClient, CoverageRequest, StaticMapCenter, StaticMapRequest, VectorTileCoord, ZarrClient, ZarrTileRequest)

_BASE_URL = "https://gis.example.test"
_WEB_PAGE = "<!DOCTYPE html><html><body>Please sign in</body></html>"

_ROW_CALLS: dict[str, Any] = {
    "list_services": lambda c: c.list_services(),
    "list_service_summaries": lambda c: c.list_service_summaries(),
    "query_features": lambda c: c.query_features("parcels", 0),
    "query_feature_set": lambda c: c.query_feature_set("parcels", 0),
    "query_features_all": lambda c: c.query_features_all("parcels", 0),
    "source.query feature-server": lambda c: c.layer("parcels", 0).query(),
    "source.query ogc-features": lambda c: c.collection("parcels").query(),
    "feature_server.query": lambda c: c.feature_server("parcels").query(0),
    "feature_server.query_all": lambda c: c.feature_server("parcels").query_all(0),
    "feature_server.query_h3": lambda c: c.feature_server("parcels").query_h3(0, 5),
    "feature_server.query_attachments": lambda c: c.feature_server("parcels").query_attachments(0, object_ids=[1]),
    "feature_server.list_attachments": lambda c: c.feature_server("parcels").list_attachments(0, 1),
    "image_server.query": lambda c: c.image_server("elevation").query(),
    "ogc_features.items": lambda c: c.ogc_features().items("parcels"),
    "ogc_features.items_all": lambda c: c.ogc_features().items_all("parcels"),
    "stac.search_items": lambda c: c.stac().search_items(),
    "stac.items_all": lambda c: c.stac().items_all("imagery"),
    "odata.features_all": lambda c: c.odata().features_all(),
    "odata.layers_all": lambda c: c.odata().layers_all(),
    "geocoder.forward_geocode": lambda c: c.geocoder().forward_geocode("1 Main St"),
    "geocoder.batch_geocode": lambda c: c.geocoder().batch_geocode(["1 Main St"]),
    "geocoder.suggest": lambda c: c.geocoder().suggest("1 Main"),
    "portal.search": lambda c: c.portal().search("parcels"),
}
_OBJECT_CALLS: dict[str, Any] = {
    "capabilities": lambda c: c.capabilities(),
    "apply_edits": lambda c: c.apply_edits("parcels", 0, adds=[{"attributes": {}}]),
    "geocoder.reverse_geocode": lambda c: c.geocoder().reverse_geocode(1, 2),
    "ogc_features.collections": lambda c: c.ogc_features().collections(),
    "map_server.metadata": lambda c: c.map_server("parcels").metadata(),
}
_CONTENT_CALLS: dict[str, Any] = {
    "export_map": lambda c: c.export_map("parcels", (0, 0, 1, 1)),
    "query_arrow": lambda c: pytest.importorskip("pyarrow") and c.query_arrow("parcels", 0),
    "map_server.tile": lambda c: c.map_server("parcels").tile(0, 0, 0),
    "image_server.tile": lambda c: c.image_server("elevation").tile(0, 0, 0),
    "vector_tiles.tile": lambda c: c.vector_tiles("parcels").tile(VectorTileCoord(0, 0, 0)),
    "ogc_maps.map": lambda c: c.ogc_maps().map(collections="parcels", bbox=(0, 0, 1, 1)),
    "wms.map": lambda c: c.wms("parcels").map(layers="0", bbox=(0, 0, 1, 1), width=1, height=1),
    "wms.capabilities": lambda c: c.wms("parcels").capabilities(),
    "wfs.capabilities": lambda c: c.wfs().capabilities(),
    "odata.metadata": lambda c: c.odata().metadata(),
    "static_map.fetch": lambda c: c.static_map().fetch(
        StaticMapRequest(service_id="parcels", center=StaticMapCenter(0, 0, 1))
    ),
    "download_attachment": lambda c: c.feature_server("parcels").download_attachment(0, 1, 2),
}
_ADMIN_LIST_CALLS: dict[str, Any] = {
    "list_folders": lambda c: c.list_folders(),
    "list_services": lambda c: c.list_services(),
    "list_connections": lambda c: c.list_connections(),
    "list_layers": lambda c: c.list_layers("default"),
    "list_proposals": lambda c: c.list_proposals(),
    "alerts.list_zones": lambda c: c.alerts.list_zones("parcels"),
    "alerts.list_rules": lambda c: c.alerts.list_rules("parcels"),
    "webhooks.list": lambda c: c.webhooks.list(),
    "schedules.list": lambda c: c.schedules.list(),
}
_ADMIN_OBJECT_CALLS: dict[str, Any] = {
    "get_version": lambda c: c.get_version(),
    "get_connection": lambda c: c.get_connection("main"),
    "get_layer_style": lambda c: c.get_layer_style(1),
    "alerts.get_rule": lambda c: c.alerts.get_rule(1),
    "webhooks.get": lambda c: c.webhooks.get(AlertChannelType.WEBHOOK),
    "schedules.get": lambda c: c.schedules.get("nightly"),
    "get_import_job": lambda c: c.get_import_job("job-1"),
}
_ADMIN_OTHER_CALLS: dict[str, Any] = {
    "get_config": lambda c: c.get_config(),
    "get_stylesheet": lambda c: c.get_stylesheet("roads"),
}

_DATA_JSON_CALLS = {**_ROW_CALLS, **_OBJECT_CALLS}
_DATA_CALLS = {**_DATA_JSON_CALLS, **_CONTENT_CALLS}
_ADMIN_JSON_CALLS = {**_ADMIN_LIST_CALLS, **_ADMIN_OBJECT_CALLS}
_ADMIN_CALLS = {**_ADMIN_JSON_CALLS, **_ADMIN_OTHER_CALLS}

_EVERY_CALL = [
    pytest.param(client_type, call, id=f"{client_type.__name__} {name}")
    for client_types, calls in (
        ((HonuaClient, AsyncHonuaClient), _DATA_CALLS),
        ((HonuaAdminClient, AsyncHonuaAdminClient), _ADMIN_CALLS),
    )
    for client_type in client_types
    for name, call in calls.items()
]
_EVERY_MODEL_CALL = [
    pytest.param(client_type, call, id=f"{client_type.__name__} {name}")
    for client_types, calls in (
        ((HonuaClient, AsyncHonuaClient), _ROW_CALLS),
        ((HonuaAdminClient, AsyncHonuaAdminClient), _ADMIN_JSON_CALLS),
    )
    for client_type in client_types
    for name, call in calls.items()
]


async def _answer(client_type: Any, call: Any, response: httpx.Response) -> Any:
    client = client_type(_BASE_URL, transport=httpx.MockTransport(lambda _request: response), max_retries=0)
    outcome = call(client)
    return await outcome if inspect.isawaitable(outcome) else outcome


@pytest.mark.anyio
@pytest.mark.parametrize(("client_type", "call"), _EVERY_CALL)
async def test_a_web_page_raises(client_type: Any, call: Any) -> None:
    with pytest.raises(HonuaResponseError, match="web page"):
        await _answer(client_type, call, httpx.Response(200, html=_WEB_PAGE))


@pytest.mark.anyio
@pytest.mark.parametrize(("client_type", "call"), _EVERY_CALL)
async def test_an_error_with_a_text_code_raises(client_type: Any, call: Any) -> None:
    body = {"error": {"code": "LAYER_OFFLINE", "message": "The layer is offline."}}
    with pytest.raises(HonuaResponseError, match="The layer is offline") as raised:
        await _answer(client_type, call, httpx.Response(200, json=body))
    assert raised.value.machine_code == "LAYER_OFFLINE"
    assert raised.value.body == body


@pytest.mark.anyio
@pytest.mark.parametrize(("client_type", "call"), _EVERY_CALL)
async def test_success_false_raises(client_type: Any, call: Any) -> None:
    body = {"success": False, "data": None, "message": "The operation failed."}
    with pytest.raises(HonuaResponseError, match="The operation failed") as raised:
        await _answer(client_type, call, httpx.Response(200, json=body))
    assert raised.value.machine_code == "invalid_response"


@pytest.mark.anyio
@pytest.mark.parametrize(("client_type", "call"), _EVERY_MODEL_CALL)
async def test_an_answer_without_its_required_members_raises(client_type: Any, call: Any) -> None:
    with pytest.raises(HonuaResponseError):
        await _answer(client_type, call, httpx.Response(200, json={"unexpected": 1}))


@pytest.mark.anyio
@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
@pytest.mark.parametrize("call", _ROW_CALLS.values(), ids=_ROW_CALLS)
async def test_an_error_next_to_other_members_reports_the_server_message(client_type: Any, call: Any) -> None:
    body = {"error": {"code": "LAYER_OFFLINE", "message": "The layer is offline."}, "layerId": 0}
    with pytest.raises(HonuaResponseError, match="The layer is offline"):
        await _answer(client_type, call, httpx.Response(200, json=body))


@pytest.mark.anyio
@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
async def test_an_xml_exception_report_instead_of_a_tile_raises(client_type: Any) -> None:
    report = (
        '<?xml version="1.0"?><ServiceExceptionReport version="1.3.0">'
        '<ServiceException code="LayerNotDefined">No layer 0</ServiceException></ServiceExceptionReport>'
    )
    with pytest.raises(HonuaResponseError, match="LayerNotDefined: No layer 0"):
        await _answer(client_type, _CONTENT_CALLS["wms.map"], httpx.Response(200, text=report))


def test_a_numeric_code_sent_as_text_maps_like_a_number() -> None:
    from honua_sdk import HonuaAuthError

    transport = httpx.MockTransport(
        lambda _request: httpx.Response(200, json={"error": {"code": "498", "message": "Invalid token."}})
    )
    with HonuaClient(_BASE_URL, transport=transport) as client, pytest.raises(HonuaAuthError) as raised:
        client.list_services()
    assert raised.value.error_code == 498


def test_problem_details_with_a_success_status_raise() -> None:
    problem = httpx.Response(
        200, json={"title": "Bad", "detail": "No such layer."}, headers={"Content-Type": "application/problem+json"}
    )
    with HonuaClient(_BASE_URL, transport=httpx.MockTransport(lambda _request: problem)) as client:
        with pytest.raises(HonuaResponseError, match="No such layer"):
            client.map_server("parcels").metadata()


@pytest.mark.parametrize(
    "body",
    [
        {"count": 0},
        {"objectIds": []},
        {"extent": {"xmin": 0}, "count": 1},
        {"features": []},
        {"features": [], "error": "rate"},
    ],
)
def test_every_kind_of_query_answer_is_accepted(body: dict[str, Any]) -> None:
    with HonuaClient(_BASE_URL, transport=httpx.MockTransport(lambda _request: httpx.Response(200, json=body))) as client:
        assert client.query_features("parcels", 0) == body


def test_answers_that_describe_a_failure_are_not_failures() -> None:
    from honua_sdk._responses import parse_json_response_body

    for body in (
        {"jobID": "1", "status": "failed", "error": {"code": "X", "message": "Script failed."}},
        {"addResults": [{"success": False, "error": {"code": 1}}]},
        {"success": False, "tableName": "parcels", "errorMessage": "Bad row"},
    ):
        assert parse_json_response_body(httpx.Response(200, json=body)) == body


def test_html_that_was_asked_for_or_stored_is_content() -> None:
    page = httpx.Response(200, html=_WEB_PAGE)
    attachment = httpx.Response(
        200, html=_WEB_PAGE, headers={"Content-Disposition": 'attachment; filename="report.html"'}
    )
    with HonuaClient(_BASE_URL, transport=httpx.MockTransport(lambda _request: page)) as client:
        assert "sign in" in str(
            client.wms("parcels").request("GetFeatureInfo", params={"info_format": "text/html"}), "utf-8"
        )
    with HonuaClient(_BASE_URL, transport=httpx.MockTransport(lambda _request: attachment)) as client:
        assert client.feature_server("parcels").download_attachment(0, 1, 2).content == _WEB_PAGE.encode()


def test_readiness_accepts_plain_text_but_not_a_web_page() -> None:
    text = httpx.MockTransport(lambda _request: httpx.Response(200, text="Ready"))
    with HonuaClient(_BASE_URL, transport=text) as client:
        assert client.readiness() == {"raw": "Ready"}
    page = httpx.MockTransport(lambda _request: httpx.Response(200, html=_WEB_PAGE))
    with HonuaClient(_BASE_URL, transport=page) as client, pytest.raises(HonuaResponseError):
        client.readiness()


class _Streamed(httpx.SyncByteStream, httpx.AsyncByteStream):
    """A body that arrives in chunks, so that nothing can read it before the call does."""

    def __init__(self, chunks: Iterable[bytes]) -> None:
        self._chunks = chunks

    def __iter__(self) -> Iterator[bytes]:
        yield from self._chunks

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            yield chunk


def _streamed(content_type: str, *chunks: bytes) -> httpx.Response:
    return httpx.Response(200, headers={"Content-Type": content_type}, stream=_Streamed(chunks))


_STREAMED_FAILURES = [
    ("text/html", b"", "web page"),
    ("application/xhtml+xml", b"", "web page"),
    ("text/html", _WEB_PAGE.encode(), "web page"),
    ("application/xhtml+xml", _WEB_PAGE.encode(), "web page"),
    ("application/octet-stream", _WEB_PAGE.encode(), "web page"),
    ("application/json", b'{"error": {"code": "OFFLINE", "message": "The layer is offline."}}', "The layer is offline"),
    ("application/json", b'{"success": false, "message": "The layer is offline."}', "The layer is offline"),
]


@pytest.mark.anyio
@pytest.mark.parametrize("client_type", [HonuaAdminClient, AsyncHonuaAdminClient])
@pytest.mark.parametrize("failure", _STREAMED_FAILURES)
async def test_an_export_that_answers_with_an_error_writes_no_file(
    client_type: Any, failure: tuple[str, bytes, str], tmp_path: Any
) -> None:
    content_type, body, reason = failure
    target = tmp_path / "export.zip"
    with pytest.raises(HonuaResponseError, match=reason):
        await _answer(
            client_type,
            lambda c: c.download_export(f"{_BASE_URL}/exports/1", destination=target),
            _streamed(content_type, body[:20], body[20:]),
        )
    assert not target.exists()


@pytest.mark.anyio
@pytest.mark.parametrize("client_type", [HonuaAdminClient, AsyncHonuaAdminClient])
@pytest.mark.parametrize("chunk_size", [1_000, 65_536, 200_000])
async def test_a_large_export_is_written_whole(client_type: Any, chunk_size: int, tmp_path: Any) -> None:
    content = b'{"type": "FeatureCollection", "features": [' + b"0," * 100_000 + b"0]}"
    chunks = [content[start : start + chunk_size] for start in range(0, len(content), chunk_size)]
    target = tmp_path / "export.json"
    await _answer(
        client_type,
        lambda c: c.download_export(f"{_BASE_URL}/exports/1", destination=target),
        _streamed("application/json", *chunks),
    )
    assert target.read_bytes() == content


@pytest.mark.anyio
@pytest.mark.parametrize("client_type", [HonuaAdminClient, AsyncHonuaAdminClient])
async def test_an_export_stops_reading_at_its_byte_limit(client_type: Any, tmp_path: Any) -> None:
    chunks_read = 0

    def chunks() -> Iterator[bytes]:
        nonlocal chunks_read
        for _ in range(50):
            chunks_read += 1
            yield b"x" * 100

    target = tmp_path / "export.bin"
    options = TransferRequestOptions(max_bytes=250)
    with pytest.raises(HonuaError, match="exceeded 250-byte limit"):
        await _answer(
            client_type,
            lambda c: c.download_export(f"{_BASE_URL}/exports/1", destination=target, request_options=options),
            httpx.Response(200, stream=_Streamed(chunks())),
        )
    assert chunks_read == 3
    assert not target.exists()


@pytest.mark.anyio
@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
@pytest.mark.parametrize("failure", _STREAMED_FAILURES)
@pytest.mark.parametrize(
    "call",
    [
        lambda c: c.zarr().tile(ZarrTileRequest(1, "WorldCRS84Quad", 2, 1, 1)),
        lambda c: c.ogc_coverages().get_coverage("1", CoverageRequest(allow_full_coverage=True)),
    ],
    ids=["zarr tile", "coverage"],
)
async def test_streamed_rasters_raise_the_reported_error(
    client_type: Any, failure: tuple[str, bytes, str], call: Any
) -> None:
    content_type, body, reason = failure
    with pytest.raises(HonuaResponseError, match=reason):
        await _answer(client_type, call, _streamed(content_type, body))


@pytest.mark.parametrize("accept", ["TEXT/HTML", "application/xhtml+xml", "image/png, text/html;level=1;q=0.001"])
def test_a_page_requested_by_media_type_is_content(accept: str) -> None:
    request = httpx.Request("GET", _BASE_URL, headers={"Accept": accept})
    check_content(httpx.Response(200, html=_WEB_PAGE, request=request))


@pytest.mark.parametrize("accept", ["text/html;q=0", "image/png, TEXT/HTML ; Q = 0.000", "application/xhtml+xml;level=1;q=0."])
def test_a_page_whose_media_type_is_refused_is_an_error(accept: str) -> None:
    request = httpx.Request("GET", _BASE_URL, headers={"Accept": accept})
    with pytest.raises(HonuaResponseError, match="web page"):
        check_content(httpx.Response(200, html=_WEB_PAGE, request=request))


@pytest.mark.anyio
async def test_a_tile_from_a_client_that_cannot_stream_is_checked() -> None:
    page = httpx.Response(200, html=_WEB_PAGE, request=httpx.Request("GET", _BASE_URL))

    class PlainClient:
        def _request(self, *_args: Any, **_kwargs: Any) -> httpx.Response:
            return page

    class AsyncPlainClient:
        async def _request(self, *_args: Any, **_kwargs: Any) -> httpx.Response:
            return page

    tile = ZarrTileRequest(1, "WorldCRS84Quad", 2, 1, 1)
    with pytest.raises(HonuaResponseError, match="web page"):
        ZarrClient(PlainClient()).tile(tile)  # type: ignore[arg-type]
    with pytest.raises(HonuaResponseError, match="web page"):
        await AsyncZarrClient(AsyncPlainClient()).tile(tile)  # type: ignore[arg-type]


def test_the_error_is_an_http_error_with_masked_content() -> None:
    error = HonuaResponseError(200, "Rejected token=abcdefgh12345678", body={"token": "abcdefgh12345678"})
    assert isinstance(error, HonuaHttpError)
    assert "abcdefgh12345678" not in f"{error} {error.body}"


def test_json_that_is_nested_too_deeply_is_a_response_error() -> None:
    deep = b"[" * 100_000 + b"]" * 100_000
    response = httpx.Response(200, content=deep, request=httpx.Request("GET", "http://example.test/items"))
    with pytest.raises(HonuaResponseError, match="not JSON"):
        decode_json(response)
