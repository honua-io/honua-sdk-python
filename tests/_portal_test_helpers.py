"""Shared mock transport helpers for Portal facade unit tests."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

import httpx

HandlerFn = Callable[[httpx.Request], httpx.Response]


def sample_portal_item(overrides: Mapping[str, Any] | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {
        "id": "svc-portal_public-feature",
        "owner": "honua",
        "created": 1_700_000_000_000,
        "modified": 1_700_000_500_000,
        "type": "Feature Service",
        "typeKeywords": ["Feature Service", "Service"],
        "title": "Portal Public Points",
        "snippet": "Public tier points",
        "description": "Public dataset",
        "tags": ["public", "points"],
        "url": "https://honua.example/rest/services/portal_public/FeatureServer",
        "access": "public",
        "extent": [[-122.45, 37.74], [-122.38, 37.80]],
        "spatialReference": "4326",
        "culture": "en-us",
        "numComments": 0,
        "numViews": 5,
    }
    if overrides:
        item.update(overrides)
    return item


def json_response(payload: Mapping[str, Any], *, status_code: int = 200) -> httpx.Response:
    return httpx.Response(status_code=status_code, json=dict(payload))


def record_transport(
    routes: Mapping[str, HandlerFn],
) -> tuple[list[httpx.Request], httpx.MockTransport]:
    recorded: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        recorded.append(request)
        path = request.url.raw_path.decode("ascii").split("?", 1)[0]
        for suffix, route_fn in routes.items():
            if path.endswith(suffix):
                return route_fn(request)
        return httpx.Response(404, json={"error": {"code": 404, "message": f"Unexpected path {path}"}})

    return recorded, httpx.MockTransport(handler)
