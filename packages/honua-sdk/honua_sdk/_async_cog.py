"""Asynchronous Cloud-Optimized GeoTIFF (COG) session and managed tile client."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

import httpx

from . import _cog_models as _cm
from . import _cog_nodata as _cn
from . import _cog_tiff as _ct
from . import _cog_transport as _ctr
from . import _cog_window as _cw
from ._client_protocol import SupportsAsyncRequest
from ._cog_origins import approved_stac_cog_url
from ._default_transport import AsyncDefaultTransport
from ._http import HTTP_LIBRARY_ERRORS, to_transport_error
from ._stream_bounds import _read_error_body_async
from .errors import HonuaCogError
from .protocols._base import BinaryResponse


class AsyncCogSession(_ctr._CogSessionBase):
    """Lazy bounded COG session for direct HTTP Range reads and managed Honua COG tiles."""

    def __init__(
        self,
        *,
        url: str | None = None,
        cloud_raster_id: int | None = None,
        options: _cm.CogSessionOptions | None = None,
    ) -> None:
        cfg = self._init_session_state(url=url, cloud_raster_id=cloud_raster_id, options=options)
        self._server_client: SupportsAsyncRequest | None = None
        self._http_client: httpx.AsyncClient | None = None
        if url is not None:
            self._init_http_client(cfg)

    def _init_http_client(self, cfg: _cm.CogSessionOptions) -> None:
        if cfg.client is not None:
            if not isinstance(cfg.client, httpx.AsyncClient):
                raise TypeError("AsyncCogSession requires an httpx.AsyncClient instance.")
            self._http_client = cfg.client
            return
        transport = cfg.transport
        if transport is not None and not isinstance(transport, httpx.AsyncBaseTransport):
            raise TypeError("AsyncCogSession requires an httpx.AsyncBaseTransport.")
        self._http_client = httpx.AsyncClient(
            timeout=_cm.DEFAULT_TIMEOUT_SECONDS,
            follow_redirects=False,
            transport=transport or AsyncDefaultTransport(),
        )
        self._owns_http_client = True

    @classmethod
    def open(cls, url: str, *, options: _cm.CogSessionOptions | None = None) -> "AsyncCogSession":
        """Open a lazy Range-bounded session against an HTTP(S) Cloud-Optimized GeoTIFF URL."""
        return cls(url=url, options=options)

    @classmethod
    def from_stac_asset(
        cls,
        asset: Mapping[str, Any],
        *,
        options: _cm.CogSessionOptions | None = None,
    ) -> "AsyncCogSession":
        """Validate a STAC GeoTIFF/COG asset mapping and open a lazy Range-bounded session."""
        return cls(url=approved_stac_cog_url(asset, options), options=options)

    @classmethod
    def from_cloud_raster(
        cls,
        client: SupportsAsyncRequest,
        cloud_raster_id: int,
        *,
        options: _cm.CogSessionOptions | None = None,
    ) -> "AsyncCogSession":
        """Create a session bound to a Honua-managed cloud raster for direct tile requests."""
        session = cls(cloud_raster_id=cloud_raster_id, options=options)
        session._server_client = client
        return session

    async def __aenter__(self) -> "AsyncCogSession":
        return self

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        await self.close()

    async def close(self) -> None:
        """Close the owned HTTP client if this session created one."""
        if self._owns_http_client and self._http_client is not None:
            await self._http_client.aclose()

    async def _read_range(self, purpose: str, offset: int, length: int) -> bytes:
        if self._url is None or self._http_client is None:
            raise HonuaCogError("invalid-candidate", "Direct HTTP Range reads require a COG URL session.")
        meta, headers = self._tracker.prepare_range(purpose, offset, length)
        try:
            async with self._http_client.stream(
                "GET",
                self._url,
                headers=_cm.range_request_headers(self._options, headers),
                extensions={"honua_stream_bounded": True},
                **self._request_options,
            ) as response:
                if _ctr.is_http_error_status(response.status_code):
                    await _read_error_body_async(response)
                self._tracker.validate_response_head(meta, response)
                chunks = bytearray()
                async for chunk in response.aiter_bytes():
                    chunks.extend(chunk)
                    if len(chunks) > meta.length:
                        self._tracker.reject_range_overflow(meta, response, len(chunks))
                return self._tracker.record_response_body(meta, response, bytes(chunks))
        except HTTP_LIBRARY_ERRORS as exc:
            raise to_transport_error(exc) from exc

    async def inspect(self) -> _cm.CogMetadata:
        """Probe the COG header and IFD chain via bounded HTTP Range requests only."""
        if self._metadata is not None:
            return self._metadata
        buf = bytearray(await self._read_range("metadata", 0, self._tracker.limits.initial_header_bytes))
        needed = _ct.required_header_extent(bytes(buf))
        while needed is not None and needed > len(buf):
            chunk = await self._read_range("metadata", len(buf), needed - len(buf))
            if not chunk:
                raise HonuaCogError("invalid-metadata", "COG header extension range returned no bytes.")
            buf.extend(chunk)
            needed = _ct.required_header_extent(bytes(buf))
        self._metadata = _ct.parse_ifd_chain(
            bytes(buf),
            size_bytes=self._tracker.size_bytes,
            etag=self._tracker.validator,
        )
        return self._metadata

    async def check_support(self, output_format: str = "png") -> _cm.CogSupportEvaluation:
        """Inspect this COG and evaluate compatibility against Honua's managed support matrix."""
        return _cm.evaluate_cog_support(await self.inspect(), output_format)

    async def read_window(
        self, bbox: Sequence[float], size: tuple[int, int], *, fill_value: float | None = None
    ) -> _cm.CogWindowData:
        """Read a bounded spatial window via minimal tile HTTP Range requests.

        Pixels outside the image, or in a tile the file does not contain, get the nodata value the
        file declares. When it declares none, pass *fill_value*; without it such a window raises
        :class:`HonuaCogError` with code ``nodata-undeclared`` before any pixel is read.

        Pixels that an internal mask hides also count as missing. They get the same value, or keep
        the stored one when the file declares none and *fill_value* is left out.

        A rotated or sheared image is refused with code ``unsupported-extent``.
        """
        bounds = _ctr.normalize_bbox(bbox)
        out_size = _ctr.normalize_window_size(size, self._tracker.limits)
        metadata = await self.inspect()
        plan = _cw.plan_window_read(metadata, bounds, out_size)
        _ctr.validate_decoded_window_budget(plan, metadata, self._tracker.limits)
        _cn.check_fill_value(metadata, fill_value)
        nodata = _cn.declared_nodata(metadata)
        mask = plan.overview.mask
        if nodata is None and (plan.has_missing_pixels or (mask is not None and fill_value is not None)):
            nodata = _cn.chosen_nodata(metadata, fill_value)
        plan = replace(plan, nodata=nodata)
        tiles = _cw.DecodedTiles()
        for target in plan.tiles:
            compressed = await self._read_range("window", target.offset, target.length)
            tiles.image[(target.tile_col, target.tile_row)] = _cw.decode_level_tile(compressed, metadata, plan.overview)
        if mask is not None:
            for target in plan.mask_tiles:
                compressed = await self._read_range("window", target.offset, target.length)
                tiles.mask[(target.tile_col, target.tile_row)] = _cw.decode_mask_tile(compressed, metadata, mask)
        samples = _cw.assemble_window(plan, tiles, metadata)
        crs = f"EPSG:{metadata.srid}" if metadata.srid is not None else None
        return _cm.CogWindowData(
            width=out_size[0],
            height=out_size[1],
            band_count=metadata.band_count,
            pixel_type=metadata.pixel_type,
            bbox=bounds,
            crs=crs,
            raw_samples=samples.raw_samples,
            valid_mask=samples.valid_mask,
            nodata=samples.nodata,
            transfer=self._tracker.snapshot(),
        )

    async def tile(self, request: _cm.CogTileRequest) -> BinaryResponse:
        """Fetch a server-rendered tile from ``GET /api/v1/cloud-rasters/{id}/tiles/{tms}/{z}/{x}/{y}.{format}``."""
        if self._server_client is None or self._cloud_raster_id is None:
            raise HonuaCogError("invalid-candidate", "Server tile requests require a cloud-raster-bound session.")
        path, params = _ctr.build_cloud_raster_tile_path(self._cloud_raster_id, request)
        return BinaryResponse.from_httpx(await self._server_client._request("GET", path, params=params))


class AsyncCogClient:
    """Asynchronous client for Honua managed Cloud-Optimized GeoTIFF tile serving and Range sessions."""

    def __init__(self, client: SupportsAsyncRequest) -> None:
        self.client = client

    async def tile(self, cloud_raster_id: int, request: _cm.CogTileRequest) -> BinaryResponse:
        """Fetch a managed COG tile and response metadata (including ``ETag``)."""
        path, params = _ctr.build_cloud_raster_tile_path(cloud_raster_id, request)
        return BinaryResponse.from_httpx(await self.client._request("GET", path, params=params))

    async def tile_bytes(self, cloud_raster_id: int, request: _cm.CogTileRequest) -> bytes:
        """Fetch a managed COG tile payload as raw bytes."""
        return (await self.tile(cloud_raster_id, request)).content

    def session(
        self,
        cloud_raster_id: int,
        *,
        options: _cm.CogSessionOptions | None = None,
    ) -> AsyncCogSession:
        """Return a session bound to a registered cloud raster on this Honua client."""
        return AsyncCogSession.from_cloud_raster(self.client, cloud_raster_id, options=options)

    def open_url(self, url: str, *, options: _cm.CogSessionOptions | None = None) -> AsyncCogSession:
        """Open a direct HTTP Range session against an HTTP(S) COG URL."""
        return AsyncCogSession.open(url, options=options or _cm.options_like(self.client))

    def open_stac_asset(
        self,
        asset: Mapping[str, Any],
        *,
        options: _cm.CogSessionOptions | None = None,
    ) -> AsyncCogSession:
        """Open a direct HTTP Range session from a STAC GeoTIFF/COG asset mapping."""
        return AsyncCogSession.from_stac_asset(asset, options=options or _cm.options_like(self.client))

    def check_support(self, metadata: _cm.CogMetadata, output_format: str = "png") -> _cm.CogSupportEvaluation:
        """Evaluate parsed COG metadata against Honua's managed direct-serve support matrix."""
        return _cm.evaluate_cog_support(metadata, output_format)


__all__ = [
    "AsyncCogClient",
    "AsyncCogSession",
]
