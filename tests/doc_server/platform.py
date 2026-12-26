"""Capabilities, sign-in, geocoding and administration of the offline server."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import parse_qs

import httpx

from tests._portal_test_helpers import sample_portal_item
from tests.admin.conftest import make_api_response, service_page
from tests.admin.test_compatibility import _make_capabilities_payload

from .routes import Answer, Routes, fixed

_PROTOCOLS = ["geoservices-feature-service", "ogc-features", "stac", "odata", "grpc"]
_CANDIDATE = {
    "address": "1600 Pennsylvania Ave NW, Washington, DC",
    "location": {"x": -77.0365, "y": 38.8977},
    "score": 99.0,
    "attributes": {"Addr_type": "PointAddress"},
}
_FOLDER = {"metadata": {"id": "folder-1", "name": "Survey", "title": "Field survey"}}
_CONNECTION = {"id": "conn-1", "name": "primary"}
_SERVICE = {"serviceName": "parcels", "description": None, "layerCount": 1, "enabledProtocols": ["FeatureServer"]}


def _item(request: httpx.Request) -> dict[str, Any]:
    """The portal's one item: a feature service on the server that the request went to."""
    return sample_portal_item({"title": "Roads", "url": str(request.url.join("/rest/services/parcels/FeatureServer"))})


def _search(request: httpx.Request, _match: re.Match[str]) -> httpx.Response:
    start = int(request.url.params.get("start", 1))
    return httpx.Response(
        200,
        json={
            "query": request.url.params["q"],
            "total": 1,
            "start": start,
            "num": int(request.url.params.get("num", 10)),
            "nextStart": -1,
            "results": [_item(request)] if start == 1 else [],
        },
    )


_BEARER_TOKEN = {"access_token": "sample-token", "token_type": "Bearer", "expires_in": 3600}


def _token(request: httpx.Request, _match: re.Match[str]) -> httpx.Response:
    form = {name: values[0] for name, values in parse_qs(request.content.decode()).items()}
    if not (form.get("username") and form.get("password")):
        return httpx.Response(200, json={"error": {"code": 400, "message": "username and password are required"}})
    return httpx.Response(200, json={"token": "portal-token", "expires": 1_900_000_000_000, "ssl": True})


def _with_etag(data: Any, status: int = 200) -> Answer:
    return lambda _request, _match: httpx.Response(status, headers={"ETag": '"catalog-17"'}, json=make_api_response(data))


portal = Routes(
    {
        "GET /sharing/rest/info": fixed({"authInfo": {"isTokenBasedSecurity": True}}),
        "POST /sharing/rest/generateToken": _token,
        "POST /oauth/token": lambda _request, _match: httpx.Response(200, json=_BEARER_TOKEN),
        "GET /sharing/rest/portals/self": fixed({"id": "p-1", "name": "Honua", "isPortal": True, "user": {"username": "alice"}}),
        "GET /sharing/rest/search": _search,
        "GET /sharing/rest/content/items/[^/]+": lambda request, _match: httpx.Response(200, json=_item(request)),
    }
)

_MCP_RESULTS: dict[str, Any] = {
    "initialize": {"protocolVersion": "2025-06-18", "capabilities": {}, "serverInfo": {"name": "honua", "version": "1"}},
    "tools/list": {"tools": [{"name": "find_parks", "annotations": {"readOnlyHint": True}}]},
    "tools/call": {"content": [{"type": "text", "text": "[]"}], "structuredContent": {"services": []}},
}


def _answer_mcp(request: httpx.Request, _match: re.Match[str]) -> httpx.Response:
    message = json.loads(request.content)
    if "id" not in message:
        return httpx.Response(202)
    return httpx.Response(200, json={"jsonrpc": "2.0", "id": message["id"], "result": _MCP_RESULTS[message["method"]]})


platform = Routes(
    {
        "POST /mcp": _answer_mcp,
        "GET /api/v1/capabilities": fixed({"serverVersion": "2026.3.9", "protocols": _PROTOCOLS}),
        "GET /api/v1/capabilities/manifest": fixed(
            {"serverVersion": "2026.3.9", "capabilities": [{"key": name, "enabled": True} for name in _PROTOCOLS]}
        ),
        "GET /rest/services/World/GeocodeServer/findAddressCandidates": fixed({"candidates": [_CANDIDATE]}),
        "GET /rest/services/World/GeocodeServer/suggest": fixed(
            {"suggestions": [{"text": _CANDIDATE["address"], "magicKey": "k-1", "isCollection": False}]}
        ),
        "GET /rest/services/World/GeocodeServer/reverseGeocode": fixed(
            {"address": {"Match_addr": _CANDIDATE["address"]}, "location": _CANDIDATE["location"]}
        ),
        "GET /api/v1/admin/capabilities": fixed(make_api_response(_make_capabilities_payload())),
        "GET /api/v1/admin/services/": fixed(make_api_response(service_page([_SERVICE]))),
        "GET /api/v1/admin/connections/?": fixed(make_api_response([_CONNECTION])),
        "GET /api/v1/admin/connections/conn-1": fixed(make_api_response(_CONNECTION)),
        "PUT /api/v1/admin/services/default/access-policy": fixed(make_api_response({"serviceName": "default"})),
        "GET /api/v1/admin/folders": _with_etag([_FOLDER]),
        "POST /api/v1/admin/folders": _with_etag(_FOLDER, status=201),
        "PUT /api/v1/admin/services/parcels/folder": _with_etag(None),
    }
)
