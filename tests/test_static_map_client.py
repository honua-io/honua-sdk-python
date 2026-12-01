"""Tests for StaticMapClient / AsyncStaticMapClient targeting Honua /static endpoints."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.errors import HonuaError, HonuaHttpError, HonuaTransportError
from honua_sdk.protocols.static_map import (
    AsyncStaticMapClient,
    HonuaStaticMapError,
    StaticMapBbox,
    StaticMapCenter,
    StaticMapClient,
    StaticMapFetchOptions,
    StaticMapMarker,
    StaticMapPath,
    StaticMapRequest,
)


class _ChunkedSyncStream(httpx.SyncByteStream):
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks

    def __iter__(self) -> Iterator[bytes]:
        yield from self._chunks


class _ChunkedAsyncStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            yield chunk


class _StubSyncClient:
    def __init__(self, base_url: str, response: httpx.Response) -> None:
        self._base_url = httpx.URL(base_url)
        self._response = response
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def _request_json(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        raise NotImplementedError

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        self.calls.append((method, path, kwargs))
        return self._response


class _StubAsyncClient:
    def __init__(self, base_url: str, response: httpx.Response) -> None:
        self._base_url = httpx.URL(base_url)
        self._response = response
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    async def _request_json(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        raise NotImplementedError

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        self.calls.append((method, path, kwargs))
        return self._response


def test_url_builder_center_bbox_overlays_and_subpath_without_network() -> None:
    def fail_if_called(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"Unexpected network call: {request.url}")

    with HonuaClient("https://demo.honua.io/gis", transport=httpx.MockTransport(fail_if_called)) as client:
        static_maps = StaticMapClient(client)
        center_req = StaticMapRequest(
            service_id="city parks",
            center=StaticMapCenter(lon=-122.4194, lat=37.7749, zoom=12),
            width=800,
            height=600,
            format="webp",
            dpi=150,
            layers=(0, 2),
            markers=(
                StaticMapMarker(lon=-122.4194, lat=37.7749, color="#FF0000"),
                StaticMapMarker(lon=-122.40, lat=37.78),
            ),
            path=StaticMapPath(
                vertices=((-122.42, 37.77), (-122.40, 37.79)),
                color="#00FF00",
                stroke_width=3.5,
            ),
            filter="status = 'open'",
        )
        built = static_maps.url(center_req)
        parsed = urlsplit(built)
        assert parsed.scheme == "https" and parsed.netloc == "demo.honua.io"
        assert parsed.path == "/gis/static/city%20parks/-122.4194,37.7749,12/800x600.webp"
        qs = parse_qs(parsed.query)
        assert qs == {
            "dpi": ["150"],
            "layers": ["0,2"],
            "markers": ["-122.4194,37.7749,#FF0000|-122.4,37.78"],
            "path": ["#00FF00:3.5|-122.42,37.77|-122.4,37.79"],
            "filter": ["status = 'open'"],
        }

        bbox_req = StaticMapRequest(
            service_id="parcels",
            bbox=StaticMapBbox(xmin=170.0, ymin=-10.0, xmax=-170.0, ymax=10.0),
            width=640,
            height=480,
            format="jpg",
            path=StaticMapPath(vertices=((170.5, -5.0), (-170.5, 5.0))),
        )
        bbox_url = urlsplit(static_maps.url(bbox_req))
        assert bbox_url.path == "/gis/static/parcels/bbox/170.0,-10.0,-170.0,10.0/640x480.jpg"
        assert parse_qs(bbox_url.query) == {"path": ["170.5,-5.0|-170.5,5.0"]}

        style_default_width = StaticMapRequest(
            service_id="parcels",
            center=StaticMapCenter(lon=0.0, lat=0.0, zoom=2),
            path=StaticMapPath(vertices=((0.0, 0.0), (1.0, 1.0)), color="blue"),
        )
        assert parse_qs(urlsplit(static_maps.url(style_default_width)).query) == {
            "path": ["blue:2.0|0.0,0.0|1.0,1.0"]
        }


def test_sync_static_map_fetch_headers_budget_and_errors() -> None:
    captured: list[httpx.Request] = []
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"abcd"

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        if request.url.path.endswith("/600x400.png"):
            return httpx.Response(
                200,
                content=png_bytes,
                headers={"Content-Type": "image/png", "ETag": '"etag-1"', "Cache-Control": "public, max-age=60"},
            )
        if request.url.path.endswith("/800x600.png"):
            return httpx.Response(
                200,
                stream=_ChunkedSyncStream([b"12345", b"67890"]),
                headers={"Content-Type": "image/png"},
            )
        if request.url.path.endswith("/900x600.png"):
            return httpx.Response(
                200,
                content=b"0123456789",
                headers={"Content-Type": "image/png", "Content-Length": "10"},
            )
        if request.url.path.endswith("/500x500.png"):
            return httpx.Response(404, json={"title": "Not Found", "detail": "Service not found", "status": 404})
        raise httpx.ConnectError("connection refused", request=request)

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(handler)) as client:
        static_maps = StaticMapClient(client, max_bytes=1024)
        req = StaticMapRequest(service_id="roads", center=StaticMapCenter(-122.4, 37.7, 10))
        image = static_maps.fetch(req, StaticMapFetchOptions(extra_headers={"X-Trace": "t1"}, timeout=5.0))
        assert image.content == png_bytes
        assert image.content_type == "image/png"
        assert image.etag == '"etag-1"'
        assert image.cache_control == "public, max-age=60"
        assert image.status_code == 200
        assert captured[0].headers["X-Trace"] == "t1"
        assert captured[0].extensions.get("honua_stream_bounded") is True

        with pytest.raises(HonuaError, match="8-byte limit"):
            static_maps.fetch(
                StaticMapRequest(service_id="roads", center=StaticMapCenter(-122.4, 37.7, 10), width=800, height=600),
                StaticMapFetchOptions(max_bytes=8),
            )
        with pytest.raises(HonuaError, match="Content-Length=10"):
            static_maps.fetch(
                StaticMapRequest(service_id="roads", center=StaticMapCenter(-122.4, 37.7, 10), width=900, height=600),
                StaticMapFetchOptions(max_bytes=8),
            )
        with pytest.raises(HonuaHttpError) as http_exc:
            static_maps.fetch(
                StaticMapRequest(service_id="missing", center=StaticMapCenter(-122.4, 37.7, 10), width=500, height=500)
            )
        assert http_exc.value.status_code == 404
        with pytest.raises(HonuaTransportError):
            static_maps.fetch(
                StaticMapRequest(service_id="down", center=StaticMapCenter(-122.4, 37.7, 10), width=300, height=300)
            )


@pytest.mark.anyio
async def test_async_static_map_parity_and_budget() -> None:
    jpeg_bytes = b"\xff\xd8\xff\xe0static"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/400x300.jpeg"):
            return httpx.Response(200, content=jpeg_bytes, headers={"Content-Type": "image/jpeg", "ETag": '"e2"'})
        if request.url.path.endswith("/800x600.png"):
            return httpx.Response(
                200,
                stream=_ChunkedAsyncStream([b"abcdef", b"ghijkl"]),
                headers={"Content-Type": "image/png"},
            )
        if request.url.path.endswith("/500x500.png"):
            return httpx.Response(400, json={"title": "Bad Request", "detail": "Invalid bbox", "status": 400})
        raise httpx.ReadTimeout("timed out", request=request)

    async with AsyncHonuaClient("https://demo.honua.io", transport=httpx.MockTransport(handler)) as client:
        static_maps = AsyncStaticMapClient(client, max_bytes=1024)
        req = StaticMapRequest(
            service_id="basemap",
            bbox=StaticMapBbox(-122.5, 37.7, -122.3, 37.9),
            width=400,
            height=300,
            format="jpeg",
        )
        assert static_maps.url(req) == "https://demo.honua.io/static/basemap/bbox/-122.5,37.7,-122.3,37.9/400x300.jpeg"
        img = await static_maps.fetch(req)
        assert img.content == jpeg_bytes and img.content_type == "image/jpeg" and img.etag == '"e2"'

        with pytest.raises(HonuaError, match="8-byte limit"):
            await static_maps.fetch(
                StaticMapRequest(service_id="basemap", center=StaticMapCenter(0.0, 0.0, 4), width=800, height=600),
                StaticMapFetchOptions(max_bytes=8),
            )
        with pytest.raises(HonuaHttpError) as http_exc:
            await static_maps.fetch(
                StaticMapRequest(service_id="basemap", center=StaticMapCenter(0.0, 0.0, 4), width=500, height=500)
            )
        assert http_exc.value.status_code == 400
        with pytest.raises(HonuaTransportError):
            await static_maps.fetch(
                StaticMapRequest(service_id="basemap", center=StaticMapCenter(0.0, 0.0, 4), width=300, height=300)
            )


@pytest.mark.anyio
async def test_static_map_custom_protocol_client_fallback() -> None:
    req = StaticMapRequest(service_id="roads", center=StaticMapCenter(1.0, 2.0, 5), dpi=72)
    resp = httpx.Response(
        200,
        content=b"12345",
        headers={"Content-Type": "image/png"},
        request=httpx.Request("GET", "https://demo.honua.io/static/roads/1.0,2.0,5/600x400.png?dpi=72"),
    )
    stub_sync = _StubSyncClient("https://demo.honua.io", resp)
    img = StaticMapClient(stub_sync, max_bytes=10).fetch(req, StaticMapFetchOptions(timeout=3.0))
    assert img.content == b"12345" and stub_sync.calls[0][0] == "GET"
    with pytest.raises(HonuaError, match="3-byte limit"):
        StaticMapClient(stub_sync, max_bytes=3).fetch(req)

    stub_async = _StubAsyncClient("https://demo.honua.io", resp)
    async_img = await AsyncStaticMapClient(stub_async, max_bytes=10).fetch(req, StaticMapFetchOptions(timeout=3.0))
    assert async_img.content == b"12345" and stub_async.calls[0][0] == "GET"
    with pytest.raises(HonuaError, match="3-byte limit"):
        await AsyncStaticMapClient(stub_async, max_bytes=3).fetch(req)


def test_static_map_validation_errors() -> None:
    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(lambda _: httpx.Response(200))) as client:
        with pytest.raises(HonuaStaticMapError, match="max_bytes"):
            StaticMapClient(client, max_bytes=0)
        with pytest.raises(HonuaStaticMapError, match="max_bytes"):
            StaticMapClient(client, max_bytes=True)

        sm = StaticMapClient(client)
        valid_center = StaticMapCenter(-122.4, 37.7, 10)
        cases = [
            (StaticMapRequest(service_id="  ", center=valid_center), "service_id"),
            (StaticMapRequest(service_id="..", center=valid_center), "Path segment"),
            (StaticMapRequest(service_id="s"), "exactly one"),
            (StaticMapRequest(service_id="s", center=valid_center, bbox=StaticMapBbox(0, 0, 1, 1)), "exactly one"),
            (StaticMapRequest(service_id="s", center=StaticMapCenter(True, 0.0, 5)), "numeric"),  # type: ignore[arg-type]
            (StaticMapRequest(service_id="s", center=StaticMapCenter(float("nan"), 0.0, 5)), "finite"),
            (StaticMapRequest(service_id="s", center=StaticMapCenter(200.0, 0.0, 5)), "within"),
            (StaticMapRequest(service_id="s", center=StaticMapCenter(0.0, 0.0, 23)), "zoom"),
            (StaticMapRequest(service_id="s", center=StaticMapCenter(0.0, 0.0, True)), "zoom"),
            (StaticMapRequest(service_id="s", bbox=StaticMapBbox(0.0, 10.0, 1.0, 10.0)), "ymin < ymax"),
            (StaticMapRequest(service_id="s", bbox=StaticMapBbox(1.0, 0.0, 1.0, 10.0)), "xmin != xmax"),
            (StaticMapRequest(service_id="s", center=valid_center, width=0), "width"),
            (StaticMapRequest(service_id="s", center=valid_center, height=False), "height"),
            (StaticMapRequest(service_id="s", center=valid_center, format="gif"), "Unsupported format"),  # type: ignore[arg-type]
            (StaticMapRequest(service_id="s", center=valid_center, dpi=96), "dpi"),  # type: ignore[arg-type]
            (StaticMapRequest(service_id="s", center=valid_center, layers=()), "non-empty"),
            (StaticMapRequest(service_id="s", center=valid_center, layers=(True,)), "integers"),
            (StaticMapRequest(service_id="s", center=valid_center, markers=(StaticMapMarker(0, 0, "a|b"),)), "marker.color"),
            (StaticMapRequest(service_id="s", center=valid_center, path=StaticMapPath(vertices=((0, 0),))), "at least 2"),
            (
                StaticMapRequest(
                    service_id="s",
                    center=valid_center,
                    path=StaticMapPath(vertices=((0, 0), (1, 1)), color="bad:color"),
                ),
                "path.color",
            ),
            (
                StaticMapRequest(
                    service_id="s",
                    center=valid_center,
                    path=StaticMapPath(vertices=((0, 0), (1, 1)), stroke_width=0.0),
                ),
                "stroke_width",
            ),
            (
                StaticMapRequest(
                    service_id="s",
                    center=valid_center,
                    path=StaticMapPath(vertices=((0, 0), (1, 1)), stroke_width=float("nan")),
                ),
                "stroke_width",
            ),
            (
                StaticMapRequest(
                    service_id="s",
                    center=valid_center,
                    path=StaticMapPath(vertices=((0, 0), (1,))),  # type: ignore[arg-type]
                ),
                "(lon, lat)",
            ),
            (StaticMapRequest(service_id="s", center=valid_center, filter="   "), "filter"),
        ]
        for bad_req, match in cases:
            with pytest.raises(HonuaStaticMapError, match=match):
                sm.url(bad_req)
        with pytest.raises(HonuaStaticMapError, match="max_bytes"):
            sm.fetch(StaticMapRequest(service_id="s", center=valid_center), StaticMapFetchOptions(max_bytes=-1))


def test_client_protocol_factories_static_map_printing_and_temporal() -> None:
    import asyncio

    from honua_sdk.protocols import (
        AsyncHonuaTemporalClient,
        AsyncPrintingClient,
        AsyncStaticMapClient,
        HonuaTemporalClient,
        PrintingClient,
        StaticMapClient,
    )

    transport = httpx.MockTransport(lambda _req: httpx.Response(200, json={}))
    with HonuaClient("https://example.test", transport=transport) as client:
        assert isinstance(client.static_map(), StaticMapClient)
        assert isinstance(client.printing(), PrintingClient)
        assert isinstance(client.temporal(), HonuaTemporalClient)

    async def _check_async() -> None:
        async with AsyncHonuaClient("https://example.test", transport=transport) as client:
            assert isinstance(client.static_map(), AsyncStaticMapClient)
            assert isinstance(client.printing(), AsyncPrintingClient)
            assert isinstance(client.temporal(), AsyncHonuaTemporalClient)

    asyncio.run(_check_async())
