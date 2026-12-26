"""Adversarial edge-case tests for geometry, batching, OAuth2, and SSE teardown."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from honua_sdk._oauth_common import OAuthError, parse_token_response, raise_for_oauth_error
from honua_sdk._retry_core import batched_answer
from honua_sdk._rings import group_rings
from honua_sdk.io._wkt import compute_extent, geojson_to_wkt, wkt_to_geojson
from honua_sdk.realtime._sse import SseConnectRequest, open_sse_stream_connection


def test_group_rings_drops_single_empty_ring() -> None:
    assert group_rings([[]]) == []


@pytest.mark.parametrize(
    ("geometry", "expected"),
    [
        ({"type": "Point", "coordinates": []}, "POINT EMPTY"),
        ({"type": "LineString", "coordinates": []}, "LINESTRING EMPTY"),
        ({"type": "Polygon", "coordinates": []}, "POLYGON EMPTY"),
        ({"type": "MultiPoint", "coordinates": []}, "MULTIPOINT EMPTY"),
        ({"type": "MultiLineString", "coordinates": []}, "MULTILINESTRING EMPTY"),
        ({"type": "MultiPolygon", "coordinates": []}, "MULTIPOLYGON EMPTY"),
        ({"type": "GeometryCollection", "geometries": []}, "GEOMETRYCOLLECTION EMPTY"),
    ],
)
def test_geojson_to_wkt_formats_empty_geometries(geometry: dict[str, Any], expected: str) -> None:
    assert geojson_to_wkt(geometry) == expected


def test_geojson_to_wkt_skips_empty_children_in_geometry_collection() -> None:
    collection = {
        "type": "GeometryCollection",
        "geometries": [{"type": "Point", "coordinates": []}, {"type": "Point", "coordinates": [1, 2]}],
    }
    assert geojson_to_wkt(collection) == "GEOMETRYCOLLECTION (POINT (1 2))"


def test_wkt_compute_extent_ignores_boolean_coordinates() -> None:
    assert compute_extent([{"type": "Point", "coordinates": [True, False]}]) is None


def test_wkt_to_geojson_handles_multipolygon_empty_member() -> None:
    assert wkt_to_geojson("MULTIPOLYGON (EMPTY)") == {"type": "MultiPolygon", "coordinates": []}


@pytest.mark.parametrize("status", [True, False])
def test_batched_answer_rejects_boolean_status(status: bool) -> None:
    response = httpx.Response(200, json={"responses": [{"status": status, "body": {}}]})
    assert batched_answer(response) is None


@pytest.mark.parametrize("expires_in", [1e30, 10**20, -1])
def test_parse_token_response_ignores_unrepresentable_expires_in(expires_in: float) -> None:
    parsed = parse_token_response({"access_token": "tok-123", "expires_in": expires_in})
    assert parsed.expires_at is None


def test_raise_for_oauth_error_redacts_secret_in_error_code() -> None:
    response = httpx.Response(400, json={"error": "Bearer eyJhbGciOiJIUzI1NiJ9.abcdef123456.sig123"})
    with pytest.raises(OAuthError) as exc_info:
        raise_for_oauth_error(response)
    assert "eyJhbGciOiJIUzI1NiJ9" not in str(exc_info.value)


def test_open_sse_closes_owned_client_when_aexit_raises_on_non_200(monkeypatch: pytest.MonkeyPatch) -> None:
    closed = False

    class FailingStreamCM:
        async def __aenter__(self) -> httpx.Response:
            return httpx.Response(503, text="unavailable")

        async def __aexit__(self, *_args: object) -> None:
            raise RuntimeError("cleanup boom")

    class FakeAsyncClient:
        def stream(self, *_args: object, **_kwargs: object) -> FailingStreamCM:
            return FailingStreamCM()

        async def aclose(self) -> None:
            nonlocal closed
            closed = True

    fake = FakeAsyncClient()
    monkeypatch.setattr(
        "honua_sdk.realtime._sse._create_sse_client",
        lambda _req, _client: (fake, fake),
    )

    with pytest.raises(RuntimeError, match="cleanup boom"):
        asyncio.run(open_sse_stream_connection(SseConnectRequest(url="https://gis.test/events")))
    assert closed is True
