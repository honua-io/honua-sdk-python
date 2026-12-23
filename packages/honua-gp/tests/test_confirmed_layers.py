"""Every read, edit and description names a layer the server confirmed."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

import honua_gp
from honua_gp._session import get_session
from honua_sdk import HonuaClient
from honua_sdk.auth import StaticAuthProvider

_SERVICE = "/rest/services/transport/FeatureServer"
_FIRST = "https://first.example.com"
_SECOND = "https://second.example.com"
_FIRST_KEY = "first-server-key"


class _TransportServer:
    """Service ``transport`` with layers roads (3) and parcels (4)."""

    def __init__(self, *, layer_list_status: int = 200) -> None:
        self.layer_list_status = layer_list_status
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == _SERVICE:
            layers = [{"id": 3, "name": "Roads"}, {"id": 4, "name": "parcels"}]
            return httpx.Response(self.layer_list_status, json={"layers": layers})
        if request.url.path.endswith("/query"):
            return httpx.Response(200, json={"features": [{"attributes": {"OBJECTID": 1}}]})
        return httpx.Response(200, json={"objectIdField": "OBJECTID", "fields": []})

    @property
    def layer_requests(self) -> list[str]:
        return [request.url.path for request in self.requests if request.url.path != _SERVICE]


def _connect(server: _TransportServer) -> None:
    honua_gp.configure(base_url=_FIRST, api_key=_FIRST_KEY, transport=httpx.MockTransport(server), max_retries=0)
    honua_gp.env.workspace = "honua://services/transport"


def _search(name: str) -> None:
    with honua_gp.da.SearchCursor(name, ["OID@"]) as cursor:
        list(cursor)


def _update(name: str) -> None:
    with honua_gp.da.UpdateCursor(name, ["OID@"]) as cursor:
        next(cursor)
        cursor.deleteRow()


def _insert(name: str) -> None:
    with honua_gp.da.InsertCursor(name, ["NAME"]) as cursor:
        cursor.insertRow(["a"])


def _select(name: str) -> None:
    honua_gp.management.MakeFeatureLayer(name, "selected")
    honua_gp.management.SelectLayerByAttribute("selected", "NEW_SELECTION", "OBJECTID > 0")


def _select_by_location(name: str, overlap_type: str = "INTERSECT", distance: Any = None) -> None:
    honua_gp.management.MakeFeatureLayer(name, "located")
    honua_gp.management.SelectLayerByLocation(
        "located", overlap_type, {"type": "Point", "coordinates": [0, 0]}, distance
    )


_LAYER_CALLS: dict[str, Callable[[str], Any]] = {
    "SearchCursor": _search,
    "UpdateCursor": _update,
    "InsertCursor": _insert,
    "GetCount": honua_gp.management.GetCount,
    "Describe": honua_gp.Describe,
    "ListFields": honua_gp.ListFields,
    "SelectLayerByAttribute": _select,
    "SelectLayerByLocation": _select_by_location,
    "Clip": lambda name: honua_gp.analysis.Clip(name, name, "clipped"),
    "Buffer": lambda name: honua_gp.analysis.Buffer(name, "buffered", "5 Meters"),
    "SpatialJoin": lambda name: honua_gp.analysis.SpatialJoin(name, name, "joined"),
    "Dissolve": lambda name: honua_gp.management.Dissolve(name, "dissolved"),
    "Project": lambda name: honua_gp.management.Project(name, "projected", 3857),
}
_LAYER_CALLS |= {
    "Buffer without a unit": lambda name: honua_gp.analysis.Buffer(name, "buffered", 5),
    "SpatialJoin without a unit": lambda name: honua_gp.analysis.SpatialJoin(
        name, name, "joined", match_option="WITHIN_A_DISTANCE", search_radius=5
    ),
    "Near without a unit": lambda name: honua_gp.analysis.Near(name, name, 5),
    "SelectLayerByLocation without a unit": lambda name: _select_by_location(name, "WITHIN_A_DISTANCE", 5),
}
_each_layer_call = pytest.mark.parametrize("call", _LAYER_CALLS.values(), ids=_LAYER_CALLS)


@_each_layer_call
def test_nothing_is_sent_for_a_layer_when_the_layer_list_is_unavailable(call: Callable[[str], Any]) -> None:
    server = _TransportServer(layer_list_status=503)
    _connect(server)

    with pytest.raises(honua_gp.HonuaGpResolveError, match="Could not read the layer list"):
        call("Roads")

    assert server.layer_requests == []


@_each_layer_call
@pytest.mark.parametrize("name", ["rivers", "honua://services/transport/9", "transport/0"])
def test_a_layer_the_service_does_not_list_is_refused(call: Callable[[str], Any], name: str) -> None:
    server = _TransportServer()
    _connect(server)

    with pytest.raises(honua_gp.HonuaGpResolveError, match="has no layer or table"):
        call(name)

    assert server.layer_requests == []


def test_a_name_without_a_service_is_refused() -> None:
    server = _TransportServer()
    _connect(server)
    honua_gp.env.workspace = None

    with pytest.raises(honua_gp.HonuaGpResolveError, match="No service is known"):
        honua_gp.management.GetCount("Roads")

    assert server.requests == []


@pytest.mark.parametrize("name", ["Roads", "roads"])
def test_a_listed_name_reads_the_layer_with_that_name(name: str) -> None:
    server = _TransportServer()
    _connect(server)

    honua_gp.management.GetCount(name)

    assert server.layer_requests == [f"{_SERVICE}/3/query"]


def test_a_layer_published_after_the_list_was_read_is_found() -> None:
    server = _TransportServer()
    published = [{"id": 3, "name": "Roads"}]

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == _SERVICE:
            return httpx.Response(200, json={"layers": published})
        return server(request)

    honua_gp.configure(base_url=_FIRST, transport=httpx.MockTransport(_handler))
    honua_gp.env.workspace = "honua://services/transport"
    honua_gp.management.GetCount("Roads")
    published.append({"id": 7, "name": "rivers"})

    honua_gp.management.GetCount("rivers")

    assert server.layer_requests[-1] == f"{_SERVICE}/7/query"


def test_a_name_two_layers_share_is_refused() -> None:
    def _handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"layers": [{"id": 0, "name": "Roads"}, {"id": 1, "name": "ROADS"}]})

    honua_gp.configure(base_url=_FIRST, transport=httpx.MockTransport(_handler))
    honua_gp.env.workspace = "honua://services/transport"

    with pytest.raises(honua_gp.HonuaGpResolveError, match=r"more than one layer or table .*\[0, 1\]"):
        honua_gp.management.GetCount("roads")


@pytest.mark.parametrize("path_map", ["{not json", '["roads"]', '{"roads": 3}'])
def test_a_malformed_path_map_is_reported(monkeypatch: pytest.MonkeyPatch, path_map: str) -> None:
    server = _TransportServer()
    _connect(server)
    monkeypatch.setenv("HONUA_GP_PATH_MAP", path_map)

    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="HONUA_GP_PATH_MAP"):
        honua_gp.management.GetCount("Roads")

    assert server.requests == []


@pytest.mark.parametrize(
    "sign_in",
    [
        {"api_key": _FIRST_KEY},
        {"bearer_token": _FIRST_KEY},
        {"auth_provider": StaticAuthProvider({"Authorization": _FIRST_KEY})},
    ],
    ids=lambda sign_in: next(iter(sign_in)),
)
def test_a_new_server_address_starts_a_clean_session(sign_in: dict[str, Any]) -> None:
    first, second = _TransportServer(), _TransportServer()
    honua_gp.configure(base_url=_FIRST, transport=httpx.MockTransport(first), **sign_in)
    honua_gp.env.workspace = "honua://services/transport"
    honua_gp.management.MakeFeatureLayer("Roads", "roads_lyr")
    honua_gp.management.GetCount("roads_lyr")

    honua_gp.configure(base_url=_SECOND, transport=httpx.MockTransport(second))

    assert get_session().list_layers() == ()
    with pytest.raises(honua_gp.HonuaGpResolveError):
        honua_gp.management.GetCount("roads_lyr")
    honua_gp.management.GetCount("Roads")
    assert second.requests
    sent = json.dumps([[str(request.url), *map(list, request.headers.items())] for request in second.requests])
    assert _FIRST_KEY not in sent
    assert "first.example.com" not in sent


def test_another_spelling_of_the_same_address_keeps_the_session() -> None:
    honua_gp.configure(base_url=_FIRST, api_key=_FIRST_KEY)
    honua_gp.management.MakeFeatureLayer("honua://services/transport/3", "roads_lyr")

    honua_gp.configure(base_url="https://FIRST.example.com:443/")

    assert get_session().api_key == _FIRST_KEY
    assert get_session().list_layers() == ("roads_lyr",)


def test_a_client_for_another_server_forgets_the_layers() -> None:
    honua_gp.configure(client=_client_for(_FIRST))
    honua_gp.management.MakeFeatureLayer("honua://services/transport/3", "roads_lyr")

    honua_gp.configure(client=_client_for(_SECOND))

    assert get_session().list_layers() == ()


def test_a_client_for_another_server_drops_the_previous_sign_in() -> None:
    honua_gp.configure(base_url=_FIRST, api_key=_FIRST_KEY)
    first_admin = get_session().admin_client()

    honua_gp.configure(client=_client_for(_SECOND))

    session = get_session()
    assert str(session.base_url).rstrip("/") == _SECOND
    assert session.api_key is None
    assert session.admin_client() is not first_admin
    assert honua_gp.management.GetCount(f"{_SECOND}/rest/services/transport/FeatureServer/3") >= 0


def test_an_injected_client_answers_only_for_its_own_server(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HONUA_BASE_URL", _SECOND)
    honua_gp.configure(client=_client_for(_FIRST))

    assert honua_gp.management.GetCount(f"{_FIRST}/rest/services/transport/FeatureServer/3") >= 0
    with pytest.raises(honua_gp.HonuaGpResolveError, match="names the server"):
        honua_gp.management.GetCount(f"{_SECOND}/rest/services/transport/FeatureServer/3")


def test_a_layer_cannot_be_made_from_another_servers_url() -> None:
    honua_gp.configure(client=_client_for(_FIRST))

    with pytest.raises(honua_gp.HonuaGpResolveError, match="names the server"):
        honua_gp.management.MakeFeatureLayer(f"{_SECOND}/rest/services/transport/FeatureServer/3", "remote")

    assert get_session().list_layers() == ()


@pytest.mark.parametrize("layer", ["roads_lyr", "copy_of_roads_lyr"])
@pytest.mark.parametrize("connect", ["base_url", "client", "environment"])
def test_a_layer_made_before_connecting_answers_only_for_its_own_server(
    monkeypatch: pytest.MonkeyPatch, connect: str, layer: str
) -> None:
    monkeypatch.delenv("HONUA_BASE_URL", raising=False)
    server = _TransportServer()
    honua_gp.management.MakeFeatureLayer(f"{_FIRST}/rest/services/transport/FeatureServer/3", "roads_lyr")
    honua_gp.management.MakeFeatureLayer("roads_lyr", "copy_of_roads_lyr")
    if connect == "base_url":
        honua_gp.configure(base_url=_SECOND, transport=httpx.MockTransport(server))
    elif connect == "client":
        honua_gp.configure(client=HonuaClient(_SECOND, transport=httpx.MockTransport(server)))
    else:
        monkeypatch.setenv("HONUA_BASE_URL", _SECOND)

    for call in (honua_gp.management.GetCount, honua_gp.management.Describe, _LAYER_CALLS["Buffer"]):
        with pytest.raises(honua_gp.HonuaGpResolveError, match="names the server"):
            call(layer)
    assert server.requests == []


def test_a_layer_made_before_connecting_reads_its_own_server() -> None:
    server = _TransportServer()
    honua_gp.management.MakeFeatureLayer(f"{_FIRST}/rest/services/transport/FeatureServer/3", "roads_lyr")
    honua_gp.configure(base_url=_FIRST, transport=httpx.MockTransport(server))

    honua_gp.management.GetCount("roads_lyr")

    assert server.layer_requests


def test_a_client_and_an_address_for_different_servers_are_refused() -> None:
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="pass one server"):
        honua_gp.configure(base_url=_FIRST, client=_client_for(_SECOND))


def _client_for(base_url: str) -> Any:
    return HonuaClient(base_url, transport=httpx.MockTransport(_TransportServer()))
