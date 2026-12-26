"""Bounded HTTP Range ledger, URL validation, and R4 tile-path helpers for COG sessions."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

from ._cog_models import (
    SUPPORTED_PUBLIC_TILE_FORMATS,
    CogMetadata,
    CogRangeRecord,
    CogSessionOptions,
    CogTileRequest,
    CogTransferLedger,
    CogTransferLimits,
    evaluate_cog_tile_matrix_set,
    range_request_options,
)
from ._http import encode_path_segment, ensure_secure_credential_transport, to_http_error
from ._redaction import authorizes_a_request
from .errors import HonuaCogError

_CONTENT_RANGE_RE = re.compile(r"^bytes\s+(\d+)-(\d+)/(\d+|\*)$", re.IGNORECASE)
_HTTP_PARTIAL_CONTENT = 206
_HTTP_OK = 200
_HTTP_REDIRECT_MIN = 300
_HTTP_REDIRECT_MAX = 399
_MAX_ZOOM_LEVEL = 30
_BBOX_LENGTH = 4
_RASTER_MEDIA_HINTS = ("tiff", "geotiff", "cog")
_RASTER_SUFFIXES = (".tif", ".tiff")
_PIXEL_BYTES: Mapping[str, int] = {
    "uint8": 1,
    "int8": 1,
    "uint16": 2,
    "int16": 2,
    "uint32": 4,
    "int32": 4,
    "float32": 4,
    "float64": 8,
}


@dataclass(frozen=True, slots=True)
class RangeRequestMeta:
    """Metadata describing one outbound bounded Range request."""

    sequence: int
    purpose: str
    offset: int
    length: int


def is_http_error_status(status_code: int) -> bool:
    """Return whether a Range response status represents a non-redirect HTTP error needing its body."""
    if status_code in (_HTTP_OK, _HTTP_PARTIAL_CONTENT):
        return False
    return not (_HTTP_REDIRECT_MIN <= status_code <= _HTTP_REDIRECT_MAX)


def validate_cog_url(url: str) -> str:
    """Validate that a direct COG URL uses http(s), has a host, and embeds no credentials."""
    candidate = url.strip()
    parsed = urlsplit(candidate)
    if parsed.username is not None or parsed.password is not None:
        raise HonuaCogError("unsafe-asset-url", "COG URL must not contain embedded credentials (user-info).")
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc or not parsed.hostname:
        raise HonuaCogError("unsafe-asset-url", "COG URL must be an absolute http(s) URL with a non-empty host.")
    return candidate


def extract_stac_cog_url(asset: Mapping[str, Any]) -> str:
    """Extract and validate a GeoTIFF/COG asset URL from a STAC asset mapping."""
    href = asset.get("href")
    if not isinstance(href, str) or not href.strip():
        raise HonuaCogError("invalid-candidate", "STAC asset is missing a non-empty 'href'.")
    media_type = asset.get("type")
    path = urlsplit(href).path.lower()
    is_geotiff_type = isinstance(media_type, str) and any(h in media_type.lower() for h in _RASTER_MEDIA_HINTS)
    is_geotiff_ext = path.endswith(_RASTER_SUFFIXES)
    if media_type is not None and not is_geotiff_type and not is_geotiff_ext:
        raise HonuaCogError("invalid-candidate", f"STAC asset does not advertise a GeoTIFF/COG type: {media_type!r}.")
    return validate_cog_url(href)


def normalize_bbox(bbox: Sequence[float]) -> tuple[float, float, float, float]:
    """Validate and normalize a four-element ``(minx, miny, maxx, maxy)`` bounding box."""
    if len(bbox) != _BBOX_LENGTH:
        raise HonuaCogError("invalid-window", "Window bbox must contain exactly four numbers (minx, miny, maxx, maxy).")
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in bbox):
        raise HonuaCogError("invalid-window", "Window bbox coordinates must be finite numbers.")
    vals = tuple(float(v) for v in bbox)
    if any(not math.isfinite(v) for v in vals):
        raise HonuaCogError("invalid-window", "Window bbox coordinates must be finite numbers.")
    if vals[0] >= vals[2] or vals[1] >= vals[3]:
        raise HonuaCogError("invalid-window", "Window bbox must satisfy minx < maxx and miny < maxy.")
    return (vals[0], vals[1], vals[2], vals[3])


def normalize_window_size(size: tuple[int, int], limits: CogTransferLimits) -> tuple[int, int]:
    """Validate requested window dimensions against ``max_window_pixels``."""
    width, height = size
    if (
        isinstance(width, bool)
        or isinstance(height, bool)
        or not isinstance(width, int)
        or not isinstance(height, int)
        or width <= 0
        or height <= 0
    ):
        raise HonuaCogError("invalid-window", "Window size must be a pair of positive integers (width, height).")
    if width * height > limits.max_window_pixels:
        raise HonuaCogError(
            "invalid-window",
            f"Requested window ({width}x{height}) exceeds max_window_pixels ({limits.max_window_pixels}).",
        )
    return (width, height)


def validate_decoded_window_budget(
    plan: Any,
    metadata: CogMetadata,
    limits: CogTransferLimits,
) -> None:
    """Fail closed when output pixels plus retained decoded tiles would exceed ``max_decoded_bytes``."""
    elem_bytes = _PIXEL_BYTES.get(metadata.pixel_type, 8)
    out_w, out_h = plan.output_size
    output_bytes = out_w * out_h * metadata.band_count * elem_bytes
    tile_bytes = plan.overview.tile_width * plan.overview.tile_height * metadata.band_count * elem_bytes
    retained_bytes = len(plan.tiles) * tile_bytes
    if plan.overview.mask is not None:
        retained_bytes += len(plan.mask_tiles) * plan.overview.mask.decoded_tile_bytes
    total_decoded = output_bytes + retained_bytes
    if total_decoded > limits.max_decoded_bytes:
        raise HonuaCogError(
            "byte-limit-exceeded",
            f"Decoded window and source tiles ({total_decoded} bytes) exceed "
            f"max_decoded_bytes ({limits.max_decoded_bytes}).",
        )


def build_cloud_raster_tile_path(
    cloud_raster_id: int,
    request: CogTileRequest,
) -> tuple[str, dict[str, Any] | None]:
    """Validate and build the managed COG standalone tile route path."""
    if isinstance(cloud_raster_id, bool) or not isinstance(cloud_raster_id, int) or cloud_raster_id <= 0:
        raise ValueError("cloud_raster_id must be a positive integer.")
    fmt = request.output_format.strip().lower()
    if fmt not in SUPPORTED_PUBLIC_TILE_FORMATS:
        raise ValueError(
            f"Unsupported COG tile format {request.output_format!r}. Supported formats: png, jpg, webp."
        )
    tms_eval = evaluate_cog_tile_matrix_set(request.tile_matrix_set)
    if not tms_eval.is_supported:
        raise HonuaCogError("unsupported-crs", tms_eval.reason)
    if any(isinstance(v, bool) or not isinstance(v, int) for v in (request.z, request.x, request.y)):
        raise ValueError("Tile coordinates (z, x, y) are out of range.")
    if request.z < 0 or request.z > _MAX_ZOOM_LEVEL or request.x < 0 or request.y < 0:
        raise ValueError("Tile coordinates (z, x, y) are out of range.")
    max_index = (1 << request.z) - 1
    if request.x > max_index or request.y > max_index:
        raise ValueError(f"Tile coordinates ({request.x}, {request.y}) exceed zoom {request.z} bounds.")
    tms_seg = encode_path_segment(request.tile_matrix_set)
    path = f"/api/v1/cloud-rasters/{cloud_raster_id}/tiles/{tms_seg}/{request.z}/{request.x}/{request.y}.{fmt}"
    params = dict(request.extra_params) if request.extra_params else None
    return (path, params)


class RangeLedgerTracker:
    """Enforces bounded HTTP Range requests and records deterministic transfer evidence."""

    def __init__(self, limits: CogTransferLimits | None = None) -> None:
        self.limits = limits or CogTransferLimits()
        self._records: list[CogRangeRecord] = []
        self._validator: str | None = None
        self._size_bytes: int | None = None
        self._metadata_requests = 0
        self._metadata_bytes = 0
        self._window_requests = 0
        self._window_bytes = 0

    @property
    def validator(self) -> str | None:
        return self._validator

    @property
    def size_bytes(self) -> int | None:
        return self._size_bytes

    def prepare_range(self, purpose: str, offset: int, length: int) -> tuple[RangeRequestMeta, dict[str, str]]:
        """Validate request/byte budgets before sending an HTTP Range request."""
        if offset < 0 or length <= 0:
            raise HonuaCogError("invalid-range", f"Invalid byte range ({offset}, {length}).")
        if length > self.limits.max_range_bytes:
            raise HonuaCogError(
                "byte-limit-exceeded",
                f"Requested range ({length} bytes) exceeds max_range_bytes ({self.limits.max_range_bytes}).",
            )
        if purpose == "metadata" and self._metadata_requests >= self.limits.max_metadata_requests:
            raise HonuaCogError("request-limit-exceeded", "Metadata range request limit exceeded.")
        if purpose == "window" and self._window_requests >= self.limits.max_window_requests:
            raise HonuaCogError("request-limit-exceeded", "Window range request limit exceeded.")
        if self._metadata_bytes + self._window_bytes >= self.limits.max_total_bytes:
            raise HonuaCogError("byte-limit-exceeded", "Total COG byte transfer limit exceeded.")
        meta = RangeRequestMeta(sequence=len(self._records) + 1, purpose=purpose, offset=offset, length=length)
        return (meta, {"Range": f"bytes={offset}-{offset + length - 1}"})

    def validate_response_head(self, meta: RangeRequestMeta, response: httpx.Response) -> None:
        """Validate status, Content-Range, Content-Length, and ETag before streaming body bytes."""
        status = response.status_code
        if _HTTP_REDIRECT_MIN <= status <= _HTTP_REDIRECT_MAX:
            self._append_rejection(meta, response, "redirect-disallowed")
            raise HonuaCogError("redirect-disallowed", f"COG range request received redirect status {status}.")
        if status == _HTTP_OK:
            self._append_rejection(meta, response, "whole-file-disallowed")
            raise HonuaCogError(
                "whole-file-disallowed",
                "Server returned HTTP 200 instead of HTTP 206 Partial Content.",
            )
        if status != _HTTP_PARTIAL_CONTENT:
            self._append_rejection(meta, response, "http-error")
            raise to_http_error(response)
        self._validate_content_range(meta, response)
        self._validate_declared_length(meta, response)
        self._validate_etag_stability(meta, response)

    def reject_range_overflow(self, meta: RangeRequestMeta, response: httpx.Response, received: int) -> None:
        """Record an aborted oversized Range body and raise ``range-overflow``."""
        self._append_rejection(meta, response, "range-overflow")
        raise HonuaCogError(
            "range-overflow",
            f"Range response exceeded requested length ({received} > {meta.length} bytes).",
        )

    def record_response_body(self, meta: RangeRequestMeta, response: httpx.Response, data: bytes) -> bytes:
        """Enforce byte budgets on a bounded Range body and record the completed request."""
        if len(data) > meta.length:
            self.reject_range_overflow(meta, response, len(data))
        self._account_budgets(meta, len(data))
        self._records.append(
            CogRangeRecord(
                sequence=meta.sequence,
                purpose=meta.purpose,
                offset=meta.offset,
                length=meta.length,
                bytes_received=len(data),
                outcome="success",
                status=response.status_code,
                content_range=response.headers.get("content-range"),
                validator=response.headers.get("etag") or response.headers.get("last-modified"),
            )
        )
        return data

    def consume_response(self, meta: RangeRequestMeta, response: httpx.Response) -> bytes:
        """Validate headers and body of an already-read HTTP Range response."""
        self.validate_response_head(meta, response)
        return self.record_response_body(meta, response, response.content)

    def _append_rejection(self, meta: RangeRequestMeta, response: httpx.Response, error_code: str) -> None:
        self._records.append(
            CogRangeRecord(
                sequence=meta.sequence,
                purpose=meta.purpose,
                offset=meta.offset,
                length=meta.length,
                bytes_received=0,
                outcome="rejected",
                status=response.status_code,
                content_range=response.headers.get("content-range"),
                validator=response.headers.get("etag") or response.headers.get("last-modified"),
                error_code=error_code,
            )
        )

    def _validate_content_range(self, meta: RangeRequestMeta, response: httpx.Response) -> None:
        content_range = response.headers.get("content-range")
        match = _CONTENT_RANGE_RE.match((content_range or "").strip())
        if match is None:
            self._append_rejection(meta, response, "invalid-range-response")
            raise HonuaCogError(
                "invalid-range-response",
                f"Missing or malformed Content-Range header: {content_range!r}.",
            )
        start, end = int(match.group(1)), int(match.group(2))
        total_raw = match.group(3)
        if start != meta.offset or end < start:
            self._append_rejection(meta, response, "invalid-range-response")
            raise HonuaCogError(
                "invalid-range-response",
                f"Content-Range {content_range!r} does not match offset {meta.offset}.",
            )
        span = end - start + 1
        if span > meta.length:
            self.reject_range_overflow(meta, response, span)
        if total_raw != "*":
            self._size_bytes = int(total_raw)

    def _validate_declared_length(self, meta: RangeRequestMeta, response: httpx.Response) -> None:
        raw_len = response.headers.get("content-length")
        if raw_len is None:
            return
        try:
            declared = int(raw_len.strip())
        except ValueError:
            self._append_rejection(meta, response, "invalid-range-response")
            raise HonuaCogError("invalid-range-response", f"Invalid Content-Length header: {raw_len!r}.") from None
        if declared < 0:
            self._append_rejection(meta, response, "invalid-range-response")
            raise HonuaCogError("invalid-range-response", f"Negative Content-Length header: {raw_len!r}.")
        if declared > meta.length:
            self.reject_range_overflow(meta, response, declared)

    def _validate_etag_stability(self, meta: RangeRequestMeta, response: httpx.Response) -> None:
        validator = response.headers.get("etag") or response.headers.get("last-modified")
        if validator is None:
            return
        if self._validator is None:
            self._validator = validator
        elif self._validator != validator:
            self._append_rejection(meta, response, "asset-changed")
            raise HonuaCogError("asset-changed", "COG validator changed between range requests.")

    def _account_budgets(self, meta: RangeRequestMeta, received: int) -> None:
        if meta.purpose == "metadata":
            self._metadata_requests += 1
            self._metadata_bytes += received
            if self._metadata_bytes > self.limits.max_metadata_bytes:
                raise HonuaCogError("byte-limit-exceeded", "COG metadata byte limit exceeded.")
        else:
            self._window_requests += 1
            self._window_bytes += received
            if self._window_bytes > self.limits.max_window_bytes:
                raise HonuaCogError("byte-limit-exceeded", "COG window byte limit exceeded.")
        if self._metadata_bytes + self._window_bytes > self.limits.max_total_bytes:
            raise HonuaCogError("byte-limit-exceeded", "COG total byte limit exceeded.")

    def snapshot(self) -> CogTransferLedger:
        """Return an immutable snapshot of all Range requests issued so far."""
        return CogTransferLedger(
            requests=len(self._records),
            bytes_fetched=self._metadata_bytes + self._window_bytes,
            metadata_requests=self._metadata_requests,
            metadata_bytes=self._metadata_bytes,
            window_requests=self._window_requests,
            window_bytes=self._window_bytes,
            ranges=tuple(self._records),
        )


class _CogSessionBase:
    """Shared state and ledger helpers inherited by sync and async COG sessions."""

    _url: str | None
    _cloud_raster_id: int | None
    _options: CogSessionOptions
    _tracker: RangeLedgerTracker
    _metadata: CogMetadata | None
    _owns_http_client: bool
    _request_options: dict[str, Any]

    def _init_session_state(
        self,
        *,
        url: str | None,
        cloud_raster_id: int | None,
        options: CogSessionOptions | None,
    ) -> CogSessionOptions:
        cfg = options or CogSessionOptions()
        if url is None and cloud_raster_id is None:
            raise ValueError("Provide either `url` or `cloud_raster_id` to open a COG session.")
        validated_url = validate_cog_url(url) if url is not None else None
        holds_credentials = cfg.holds_credentials
        if validated_url is not None:
            holds_credentials |= any(authorizes_a_request(name) for name in httpx.URL(validated_url).params)
            ensure_secure_credential_transport(
                validated_url, has_credentials=holds_credentials, allow_insecure_http=cfg.allow_insecure_http
            )
        self._url = validated_url
        self._cloud_raster_id = cloud_raster_id
        self._options = cfg
        self._tracker = RangeLedgerTracker(cfg.limits)
        self._metadata = None
        self._owns_http_client = False
        self._request_options = range_request_options(cfg)
        if holds_credentials:
            # A redirect could take a credential of the caller to another host.
            self._request_options["follow_redirects"] = False
        return cfg

    def transfer(self) -> CogTransferLedger:
        """Return the deterministic HTTP Range ledger recorded by this session."""
        return self._tracker.snapshot()
