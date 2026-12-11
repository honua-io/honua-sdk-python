"""Tests for data-plane ZarrClient / AsyncZarrClient datacube tiles and tile-readiness assessment."""

from __future__ import annotations

import dataclasses
from typing import Any, Literal

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.errors import HonuaHttpError
from honua_sdk.protocols import (
    AsyncZarrClient,
    HonuaZarrError,
    ZarrClient,
    ZarrClientOptions,
    ZarrReadinessOptions,
    ZarrStoreRegistration,
    ZarrTileRequest,
    ZarrVariableMetadata,
)
from honua_sdk.protocols._zarr_codec import (
    enforce_byte_limit,
    normalize_client_options,
    require_non_negative_int,
    require_text,
)
from honua_sdk.protocols._zarr_models import assess_registration

def _scanned_registration(zarr_format: Literal[2, 3] = 3, srid: int = 4326) -> ZarrStoreRegistration:
    dtype = "float32" if zarr_format == 3 else "<f4"
    comp = "gzip" if zarr_format == 3 else "zlib"
    var = ZarrVariableMetadata("temp", (10, 256, 256), (1, 64, 64), dtype, comp, ("time", "lat", "lon"))
    return ZarrStoreRegistration(
        id=7, layer_id=42, name="sst", description="Sea surface temperature", provider="AwsS3",
        bucket="honua-datacubes", root_path="sst/v3.zarr", zarr_format=zarr_format, srid=srid,
        variable_count=1, primary_variable="temp", variables=(var,),
        metadata_scanned_at="2026-10-25T00:00:00Z", created_at="2026-10-25T00:00:00Z",
    )


def _pending_registration() -> ZarrStoreRegistration:
    return ZarrStoreRegistration(
        id=7, layer_id=42, name="sst", description="Sea surface temperature", provider="AwsS3",
        bucket="honua-datacubes", root_path="sst/v3.zarr", zarr_format=None, srid=None,
        variable_count=None, primary_variable=None, variables=None,
        metadata_scanned_at=None, created_at="2026-10-25T00:00:00Z",
    )


def _zarr_handler(request: httpx.Request) -> httpx.Response:
    routes: dict[tuple[str, str], httpx.Response] = {
        ("GET", "/api/v1/datacubes/42/tiles/WorldCRS84Quad/2/1/1"): httpx.Response(
            200, content=b"\x89PNG\r\n\x1a\npng", headers={"Content-Type": "image/png"}
        ),
        ("GET", "/api/v1/datacubes/42/tiles/WorldCRS84Quad/2/9/9"): httpx.Response(204),
        ("GET", "/api/v1/datacubes/42/tiles/WorldCRS84Quad/2/8/8"): httpx.Response(
            200, content=b"bad", headers={"Content-Type": "text/plain"}
        ),
        ("GET", "/api/v1/datacubes/42/tiles/WorldCRS84Quad/2/7/7"): httpx.Response(
            202, content=b"", headers={"Content-Type": "image/png"}
        ),
    }
    return routes.get((request.method, request.url.path), httpx.Response(404, json={"detail": "Not found"}))


def test_zarr_client_is_strictly_data_plane() -> None:
    admin_methods = ("register_store", "list_stores", "get_store", "refresh_store", "unregister_store")
    for name in admin_methods:
        assert not hasattr(ZarrClient, name)
        assert not hasattr(AsyncZarrClient, name)
    assert not hasattr(ZarrClientOptions(), "admin_base_path")


def test_sync_zarr_tiles_and_readiness() -> None:
    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_zarr_handler)) as client:
        zarr = client.zarr()
        assert isinstance(zarr, ZarrClient)
        readiness = ZarrReadinessOptions((-180.0, -90.0, 180.0, 90.0), 4326)
        assert zarr.assess(_scanned_registration(), readiness).server_tile_handoff == "ready"
        zarr.assert_tile_ready(_scanned_registration(), readiness)

        tile_req = ZarrTileRequest(42, "WorldCRS84Quad", 2, 1, 1, "temp", "2026-10-25T00:00:00Z", 0)
        assert zarr.tile_url(tile_req).endswith(
            "/api/v1/datacubes/42/tiles/WorldCRS84Quad/2/1/1?variable=temp&datetime=2026-10-25T00%3A00%3A00Z&elevation=0"
        )
        tile = zarr.tile(tile_req)
        assert tile.status_code == 200 and tile.content_type == "image/png"
        empty = zarr.tile(ZarrTileRequest(42, "WorldCRS84Quad", 2, 9, 9))
        assert empty.status_code == 204 and empty.content == b"" and empty.content_type is None


@pytest.mark.anyio
async def test_async_zarr_tiles_and_readiness() -> None:
    async with AsyncHonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_zarr_handler)) as client:
        zarr = client.zarr()
        assert isinstance(zarr, AsyncZarrClient)
        zarr.assert_tile_ready(_scanned_registration(), ZarrReadinessOptions((-180.0, -90.0, 180.0, 90.0), 4326))
        assert "/api/v1/datacubes/42/tiles/" in zarr.tile_url(ZarrTileRequest(42, "WorldCRS84Quad", 2, 1, 1))
        assert (await zarr.tile(ZarrTileRequest(42, "WorldCRS84Quad", 2, 1, 1))).status_code == 200


def test_zarr_validation_and_tile_error_guards() -> None:
    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_zarr_handler)) as client:
        with pytest.raises(HonuaZarrError, match="relative /api/v1/"):
            ZarrClient(client, ZarrClientOptions(datacube_base_path="/bad/path"))
        with pytest.raises(HonuaZarrError, match="disallowed path"):
            ZarrClient(client, ZarrClientOptions(datacube_base_path="/api/v1/bad?x=1"))
        with pytest.raises(HonuaZarrError) as exc_info:
            ZarrClient(client, ZarrClientOptions(max_tile_response_bytes=4)).tile(
                ZarrTileRequest(42, "WorldCRS84Quad", 2, 1, 1)
            )
        assert exc_info.value.code == "response-too-large"

        zarr = client.zarr()
        with pytest.raises(HonuaZarrError, match="image/png"):
            zarr.tile(ZarrTileRequest(42, "WorldCRS84Quad", 2, 8, 8))
        with pytest.raises(HonuaZarrError, match="unexpected status"):
            zarr.tile(ZarrTileRequest(42, "WorldCRS84Quad", 2, 7, 7))
        with pytest.raises(HonuaHttpError):
            zarr.tile(ZarrTileRequest(42, "WorldCRS84Quad", 2, 3, 3))
        with pytest.raises(HonuaZarrError, match="positive integer"):
            zarr.tile(ZarrTileRequest(42, "WorldCRS84Quad", 2, 1, 1, max_response_bytes=0))


def test_zarr_streaming_aborts_before_buffering_oversized_tile() -> None:
    consumed = {"chunks": 0}

    class _SyncOversizedStream(httpx.SyncByteStream):
        def __iter__(self) -> Any:
            consumed["chunks"] += 1
            yield b"a" * 32
            consumed["chunks"] += 1
            yield b"b" * 32

    def _handler(request: httpx.Request) -> httpx.Response:
        if "declared" in request.url.path:
            return httpx.Response(
                200, stream=_SyncOversizedStream(), headers={"Content-Type": "image/png", "Content-Length": "999"}
            )
        return httpx.Response(200, stream=_SyncOversizedStream(), headers={"Content-Type": "image/png"})

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_handler)) as client:
        zarr = client.zarr()
        with pytest.raises(HonuaZarrError) as err:
            zarr.tile(ZarrTileRequest(7, "declared", 2, 1, 1, max_response_bytes=16))
        assert err.value.code == "response-too-large" and consumed["chunks"] == 0
        with pytest.raises(HonuaZarrError) as err:
            zarr.tile(ZarrTileRequest(42, "WorldCRS84Quad", 2, 1, 1, max_response_bytes=16))
        assert err.value.code == "response-too-large" and consumed["chunks"] == 1


@pytest.mark.anyio
async def test_async_zarr_streaming_aborts_before_buffering_oversized_body() -> None:
    consumed = {"chunks": 0}

    class _AsyncOversizedStream(httpx.AsyncByteStream):
        async def __aiter__(self) -> Any:
            consumed["chunks"] += 1
            yield b"a" * 32
            consumed["chunks"] += 1
            yield b"b" * 32

    def _handler(request: httpx.Request) -> httpx.Response:
        if "missing" in request.url.path:
            return httpx.Response(404, json={"detail": "missing"})
        return httpx.Response(200, stream=_AsyncOversizedStream(), headers={"Content-Type": "image/png"})

    async with AsyncHonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_handler)) as client:
        zarr = client.zarr()
        with pytest.raises(HonuaZarrError) as err:
            await zarr.tile(ZarrTileRequest(42, "WorldCRS84Quad", 2, 1, 1, max_response_bytes=16))
        assert err.value.code == "response-too-large" and consumed["chunks"] == 1
        with pytest.raises(HonuaHttpError):
            await zarr.tile(ZarrTileRequest(42, "missing", 2, 1, 1))


def test_zarr_readiness_failures() -> None:
    pending = _pending_registration()
    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_zarr_handler)) as client:
        with pytest.raises(HonuaZarrError) as pending_err:
            client.zarr().assert_tile_ready(pending, ZarrReadinessOptions((-10, -10, 10, 10), 4326))
        assert pending_err.value.code == "metadata-pending"

    reg = _scanned_registration(zarr_format=2, srid=4326)
    bad_assess = assess_registration(reg, ZarrReadinessOptions((10, 10, 5, 5), 3857, variable="missing"))
    assert {"spatial-reference-mismatch", "missing-spatial-extent", "no-tileable-variable"} <= {
        f.code for f in bad_assess.failures
    }

    bad_var = ZarrVariableMetadata("bad", (0, 2), (2,), ">f4", "blosc", ("z",))
    broken = dataclasses.replace(reg, variables=(bad_var,), primary_variable="bad")
    var_codes = {f.code for f in assess_registration(broken, ZarrReadinessOptions((-10, -10, 10, 10), 4326)).failures}
    assert var_codes == {"no-tileable-variable", "unsupported-codec", "unsupported-dtype", "ambiguous-dimensions"}
    no_srid = dataclasses.replace(reg, srid=None)
    assert assess_registration(no_srid, ZarrReadinessOptions((-10, -10, 10, 10), 4326)).failures[0].code == (
        "missing-spatial-reference"
    )


def test_zarr_codec_limits_and_paths() -> None:
    with pytest.raises(HonuaZarrError, match="non-integer"):
        enforce_byte_limit(b"ok", "abc", 100)
    with pytest.raises(HonuaZarrError, match="negative"):
        enforce_byte_limit(b"ok", "-1", 100)
    with pytest.raises(HonuaZarrError, match="exceeded"):
        enforce_byte_limit(b"ok", "500", 100)
    with pytest.raises(HonuaZarrError, match="positive integer"):
        normalize_client_options(ZarrClientOptions(max_tile_response_bytes=0))
    with pytest.raises(HonuaZarrError, match="non-empty string"):
        require_text("  ", "field")
    with pytest.raises(HonuaZarrError, match="non-negative integer"):
        require_non_negative_int(-1, "z")


def test_zarr_tile_stream_is_bounded_and_does_not_follow_redirects() -> None:
    seen_extensions: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        seen_extensions.append(dict(request.extensions))
        if request.url.path.endswith("/1/1"):
            return httpx.Response(302, headers={"Location": "https://evil.example/tile.png"})
        return httpx.Response(500, content=b"E" * 100_000)

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_handler), follow_redirects=True) as client:
        with pytest.raises(HonuaHttpError) as redir_err:
            client.zarr().tile(ZarrTileRequest(42, "WorldCRS84Quad", 2, 1, 1))
        assert redir_err.value.status_code == 302
        with pytest.raises(HonuaHttpError) as err500:
            client.zarr().tile(ZarrTileRequest(42, "WorldCRS84Quad", 2, 2, 2))
        assert len(str(err500.value.body)) <= 65_536
    assert all(ext.get("honua_stream_bounded") is True for ext in seen_extensions)
