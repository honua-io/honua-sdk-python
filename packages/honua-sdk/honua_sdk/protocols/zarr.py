"""Zarr store metadata, datacube tile, and array/chunk clients."""

from __future__ import annotations

from typing import Literal

from honua_sdk._client_protocol import SupportsAsyncRequest, SupportsSyncRequest
from honua_sdk.errors import HonuaHttpError

from ._base import _AsyncProtocol, _SyncProtocol
from ._zarr_codec import (
    HTTP_NOT_FOUND,
    build_array_subpath,
    build_chunk_key,
    build_chunk_result,
    build_register_payload,
    build_tile_path,
    enforce_byte_limit,
    metadata_candidates,
    normalize_client_options,
    parse_array_metadata,
    parse_json_bytes,
    parse_registration,
    parse_registration_list,
    parse_tile_response,
    require_non_negative_int,
    require_positive_int,
)
from ._zarr_models import (
    DEFAULT_ZARR_CHUNK_BYTES,
    DEFAULT_ZARR_METADATA_BYTES,
    DEFAULT_ZARR_TILE_BYTES,
    HonuaZarrError,
    RegisterZarrStoreRequest,
    ZarrArrayMetadata,
    ZarrChunkData,
    ZarrChunkRequest,
    ZarrClientOptions,
    ZarrMaturityAssessment,
    ZarrMaturityFailure,
    ZarrMaturityFailureCode,
    ZarrReadinessOptions,
    ZarrStorageProvider,
    ZarrStoreRegistration,
    ZarrTileRequest,
    ZarrTileResult,
    ZarrVariableMetadata,
    assert_registration_ready,
    assess_registration,
    decode_zarr_chunk_numpy,
)

__all__ = [
    "DEFAULT_ZARR_CHUNK_BYTES",
    "DEFAULT_ZARR_METADATA_BYTES",
    "DEFAULT_ZARR_TILE_BYTES",
    "AsyncZarrClient",
    "HonuaZarrError",
    "RegisterZarrStoreRequest",
    "ZarrArrayMetadata",
    "ZarrChunkData",
    "ZarrChunkRequest",
    "ZarrClient",
    "ZarrClientOptions",
    "ZarrMaturityAssessment",
    "ZarrMaturityFailure",
    "ZarrMaturityFailureCode",
    "ZarrReadinessOptions",
    "ZarrStorageProvider",
    "ZarrStoreRegistration",
    "ZarrTileRequest",
    "ZarrTileResult",
    "ZarrVariableMetadata",
    "decode_zarr_chunk_numpy",
]


class ZarrClient(_SyncProtocol):
    """Synchronous Zarr registration, datacube tile, and array/chunk client."""

    def __init__(self, client: SupportsSyncRequest, options: ZarrClientOptions | None = None) -> None:
        super().__init__(client)
        self.options = normalize_client_options(options)

    def _bounded_json(self, method: str, path: str, body: dict[str, object] | None = None) -> object:
        resp = self.client._request(method, path, json_body=body, headers={"Accept": "application/json"})
        limit = self.options.max_metadata_response_bytes
        enforce_byte_limit(resp.content, resp.headers.get("content-length"), limit)
        return parse_json_bytes(resp.content, limit)

    def register_store(self, request: RegisterZarrStoreRequest) -> ZarrStoreRegistration:
        """Register a Zarr store under ``POST /api/v1/admin/zarr-stores``."""
        payload = build_register_payload(request)
        return parse_registration(self._bounded_json("POST", self.options.admin_base_path, payload))

    def list_stores(self, layer_id: int) -> tuple[ZarrStoreRegistration, ...]:
        """List registered Zarr stores for a layer."""
        lid = require_non_negative_int(layer_id, "layer_id")
        return parse_registration_list(self._bounded_json("GET", f"{self.options.admin_base_path}?layerId={lid}"))

    def get_store(self, store_id: int) -> ZarrStoreRegistration:
        """Fetch one Zarr store registration by identifier."""
        sid = require_positive_int(store_id, "store_id")
        return parse_registration(self._bounded_json("GET", f"{self.options.admin_base_path}/{sid}"))

    def refresh_store(self, store_id: int) -> ZarrStoreRegistration:
        """Trigger a server metadata re-scan for a registered Zarr store."""
        sid = require_positive_int(store_id, "store_id")
        return parse_registration(self._bounded_json("POST", f"{self.options.admin_base_path}/{sid}/refresh"))

    def unregister_store(self, store_id: int) -> None:
        """Unregister a Zarr store by identifier."""
        sid = require_positive_int(store_id, "store_id")
        self.client._request("DELETE", f"{self.options.admin_base_path}/{sid}", headers={"Accept": "application/json"})

    def assess(self, registration: ZarrStoreRegistration, options: ZarrReadinessOptions) -> ZarrMaturityAssessment:
        """Evaluate whether a registration is ready for server datacube tile serving."""
        return assess_registration(registration, options)

    def assert_tile_ready(self, registration: ZarrStoreRegistration, options: ZarrReadinessOptions) -> None:
        """Raise :class:`HonuaZarrError` if the registration cannot serve tiles."""
        assert_registration_ready(registration, options)

    def tile_url(self, request: ZarrTileRequest) -> str:
        """Build the datacube tile request URL without issuing an HTTP call."""
        path = build_tile_path(self.options.datacube_base_path, request)
        return f"{str(self.client._base_url).rstrip('/')}{path}"

    def tile(self, request: ZarrTileRequest) -> ZarrTileResult:
        """Fetch one bounded PNG datacube tile (200) or empty non-intersecting result (204)."""
        path = build_tile_path(self.options.datacube_base_path, request)
        raw_limit = (
            self.options.max_tile_response_bytes
            if request.max_response_bytes is None
            else request.max_response_bytes
        )
        limit = require_positive_int(raw_limit, "max_response_bytes")
        resp = self.client._request("GET", path, headers={"Accept": "image/png"})
        content = enforce_byte_limit(resp.content, resp.headers.get("content-length"), limit)
        hdrs = {k.lower(): v for k, v in resp.headers.items()}
        body, ctype, status = parse_tile_response(resp.status_code, hdrs, content)
        return ZarrTileResult(content=body, content_type=ctype, status_code=status, request_url=str(resp.url))

    def read_array_metadata(
        self, store_path: str, array_path: str = "", zarr_format: Literal[2, 3] | None = None
    ) -> ZarrArrayMetadata:
        """Read Zarr v3 ``zarr.json`` or v2 ``.zarray`` metadata from a store path."""
        candidates = metadata_candidates(zarr_format)
        for idx, leaf in enumerate(candidates):
            try:
                raw = self._bounded_json("GET", build_array_subpath(store_path, array_path, leaf))
            except HonuaHttpError as exc:
                if exc.status_code == HTTP_NOT_FOUND and idx + 1 < len(candidates):
                    continue
                raise
            if not isinstance(raw, dict):
                raise HonuaZarrError("invalid-response", f"Expected JSON object in {leaf}.")
            return parse_array_metadata(raw)
        raise HonuaZarrError("invalid-response", "No Zarr array metadata document was found.")

    def read_chunk(self, store_path: str, chunk: ZarrChunkRequest) -> ZarrChunkData:
        """Read one bounded Zarr array chunk and decompress known codecs."""
        path = build_array_subpath(store_path, chunk.array_path, build_chunk_key(chunk))
        raw_limit = (
            self.options.max_chunk_response_bytes
            if chunk.max_response_bytes is None
            else chunk.max_response_bytes
        )
        limit = require_positive_int(raw_limit, "max_response_bytes")
        resp = self.client._request("GET", path, headers={"Accept": "application/octet-stream"})
        raw_bytes = enforce_byte_limit(resp.content, resp.headers.get("content-length"), limit)
        return build_chunk_result(chunk, (raw_bytes, limit), str(resp.url))


class AsyncZarrClient(_AsyncProtocol):
    """Asynchronous Zarr registration, datacube tile, and array/chunk client."""

    def __init__(self, client: SupportsAsyncRequest, options: ZarrClientOptions | None = None) -> None:
        super().__init__(client)
        self.options = normalize_client_options(options)

    async def _bounded_json(self, method: str, path: str, body: dict[str, object] | None = None) -> object:
        resp = await self.client._request(method, path, json_body=body, headers={"Accept": "application/json"})
        limit = self.options.max_metadata_response_bytes
        enforce_byte_limit(resp.content, resp.headers.get("content-length"), limit)
        return parse_json_bytes(resp.content, limit)

    async def register_store(self, request: RegisterZarrStoreRequest) -> ZarrStoreRegistration:
        """Register a Zarr store under ``POST /api/v1/admin/zarr-stores``."""
        payload = build_register_payload(request)
        return parse_registration(await self._bounded_json("POST", self.options.admin_base_path, payload))

    async def list_stores(self, layer_id: int) -> tuple[ZarrStoreRegistration, ...]:
        """List registered Zarr stores for a layer."""
        lid = require_non_negative_int(layer_id, "layer_id")
        return parse_registration_list(
            await self._bounded_json("GET", f"{self.options.admin_base_path}?layerId={lid}")
        )

    async def get_store(self, store_id: int) -> ZarrStoreRegistration:
        """Fetch one Zarr store registration by identifier."""
        sid = require_positive_int(store_id, "store_id")
        return parse_registration(await self._bounded_json("GET", f"{self.options.admin_base_path}/{sid}"))

    async def refresh_store(self, store_id: int) -> ZarrStoreRegistration:
        """Trigger a server metadata re-scan for a registered Zarr store."""
        sid = require_positive_int(store_id, "store_id")
        return parse_registration(await self._bounded_json("POST", f"{self.options.admin_base_path}/{sid}/refresh"))

    async def unregister_store(self, store_id: int) -> None:
        """Unregister a Zarr store by identifier."""
        sid = require_positive_int(store_id, "store_id")
        await self.client._request(
            "DELETE", f"{self.options.admin_base_path}/{sid}", headers={"Accept": "application/json"}
        )

    def assess(self, registration: ZarrStoreRegistration, options: ZarrReadinessOptions) -> ZarrMaturityAssessment:
        """Evaluate whether a registration is ready for server datacube tile serving."""
        return assess_registration(registration, options)

    def assert_tile_ready(self, registration: ZarrStoreRegistration, options: ZarrReadinessOptions) -> None:
        """Raise :class:`HonuaZarrError` if the registration cannot serve tiles."""
        assert_registration_ready(registration, options)

    def tile_url(self, request: ZarrTileRequest) -> str:
        """Build the datacube tile request URL without issuing an HTTP call."""
        path = build_tile_path(self.options.datacube_base_path, request)
        return f"{str(self.client._base_url).rstrip('/')}{path}"

    async def tile(self, request: ZarrTileRequest) -> ZarrTileResult:
        """Fetch one bounded PNG datacube tile (200) or empty non-intersecting result (204)."""
        path = build_tile_path(self.options.datacube_base_path, request)
        raw_limit = (
            self.options.max_tile_response_bytes
            if request.max_response_bytes is None
            else request.max_response_bytes
        )
        limit = require_positive_int(raw_limit, "max_response_bytes")
        resp = await self.client._request("GET", path, headers={"Accept": "image/png"})
        content = enforce_byte_limit(resp.content, resp.headers.get("content-length"), limit)
        hdrs = {k.lower(): v for k, v in resp.headers.items()}
        body, ctype, status = parse_tile_response(resp.status_code, hdrs, content)
        return ZarrTileResult(content=body, content_type=ctype, status_code=status, request_url=str(resp.url))

    async def read_array_metadata(
        self, store_path: str, array_path: str = "", zarr_format: Literal[2, 3] | None = None
    ) -> ZarrArrayMetadata:
        """Read Zarr v3 ``zarr.json`` or v2 ``.zarray`` metadata from a store path."""
        candidates = metadata_candidates(zarr_format)
        for idx, leaf in enumerate(candidates):
            try:
                raw = await self._bounded_json("GET", build_array_subpath(store_path, array_path, leaf))
            except HonuaHttpError as exc:
                if exc.status_code == HTTP_NOT_FOUND and idx + 1 < len(candidates):
                    continue
                raise
            if not isinstance(raw, dict):
                raise HonuaZarrError("invalid-response", f"Expected JSON object in {leaf}.")
            return parse_array_metadata(raw)
        raise HonuaZarrError("invalid-response", "No Zarr array metadata document was found.")

    async def read_chunk(self, store_path: str, chunk: ZarrChunkRequest) -> ZarrChunkData:
        """Read one bounded Zarr array chunk and decompress known codecs."""
        path = build_array_subpath(store_path, chunk.array_path, build_chunk_key(chunk))
        raw_limit = (
            self.options.max_chunk_response_bytes
            if chunk.max_response_bytes is None
            else chunk.max_response_bytes
        )
        limit = require_positive_int(raw_limit, "max_response_bytes")
        resp = await self.client._request("GET", path, headers={"Accept": "application/octet-stream"})
        raw_bytes = enforce_byte_limit(resp.content, resp.headers.get("content-length"), limit)
        return build_chunk_result(chunk, (raw_bytes, limit), str(resp.url))
