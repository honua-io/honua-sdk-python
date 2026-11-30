"""Data models and errors for Honua Zarr store, tile, and array/chunk operations."""

from __future__ import annotations

import importlib
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from honua_sdk.errors import HonuaError

ZarrStorageProvider = Literal["AwsS3", "AzureBlob", "Local"]
ZarrMaturityFailureCode = Literal[
    "metadata-pending",
    "missing-spatial-extent",
    "no-tileable-variable",
    "missing-spatial-reference",
    "spatial-reference-mismatch",
    "unsupported-version",
    "unsupported-codec",
    "unsupported-dtype",
    "ambiguous-dimensions",
]
ZarrErrorCode = Literal[
    "invalid-request",
    "invalid-response",
    "response-too-large",
    "metadata-pending",
    "missing-spatial-extent",
    "no-tileable-variable",
    "missing-spatial-reference",
    "spatial-reference-mismatch",
    "unsupported-version",
    "unsupported-codec",
    "unsupported-dtype",
    "ambiguous-dimensions",
    "service-error",
]

DEFAULT_ZARR_METADATA_BYTES = 2 * 1024 * 1024
DEFAULT_ZARR_TILE_BYTES = 2 * 1024 * 1024
DEFAULT_ZARR_CHUNK_BYTES = 4 * 1024 * 1024


class HonuaZarrError(HonuaError):
    """Typed client-boundary failure raised by Zarr operations."""

    def __init__(
        self,
        code: ZarrErrorCode,
        message: str,
        detail: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.detail: Mapping[str, Any] = dict(detail or {})


@dataclass(frozen=True, slots=True)
class ZarrClientOptions:
    """Data-plane path and response-size limits for :class:`ZarrClient`."""

    datacube_base_path: str = "/api/v1/datacubes"
    max_metadata_response_bytes: int = DEFAULT_ZARR_METADATA_BYTES
    max_tile_response_bytes: int = DEFAULT_ZARR_TILE_BYTES
    max_chunk_response_bytes: int = DEFAULT_ZARR_CHUNK_BYTES


@dataclass(frozen=True, slots=True)
class ZarrVariableMetadata:
    """Scanned array metadata for one variable in a Zarr store."""

    name: str
    shape: tuple[int, ...]
    chunks: tuple[int, ...]
    data_type: str
    compressor: str | None
    dimension_names: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ZarrStoreRegistration:
    """Scanned Zarr store metadata used for client-side tile readiness checks."""

    id: int
    layer_id: int
    name: str
    description: str | None
    provider: ZarrStorageProvider
    bucket: str
    root_path: str
    zarr_format: Literal[2, 3] | None
    srid: int | None
    variable_count: int | None
    primary_variable: str | None
    variables: tuple[ZarrVariableMetadata, ...] | None
    metadata_scanned_at: str | None
    created_at: str


@dataclass(frozen=True, slots=True)
class ZarrReadinessOptions:
    """Coverage extent and target grid inputs for tile-readiness assessment."""

    storage_extent: tuple[float, float, float, float]
    tile_matrix_srid: int
    variable: str | None = None


@dataclass(frozen=True, slots=True)
class ZarrMaturityFailure:
    """One blocking reason why a Zarr registration cannot serve tiles yet."""

    code: ZarrMaturityFailureCode
    message: str
    variable: str | None = None


@dataclass(frozen=True, slots=True)
class ZarrMaturityAssessment:
    """Readiness summary for server-side Zarr tile rendering."""

    maturity: Literal["experimental"]
    metadata: Literal["ready", "pending"]
    server_tile_handoff: Literal["ready", "unavailable"]
    direct_object_store_read: Literal["unavailable"]
    failures: tuple[ZarrMaturityFailure, ...]


@dataclass(frozen=True, slots=True)
class ZarrTileRequest:
    """Request parameters for a rendered datacube PNG tile."""

    layer_id: int
    tile_matrix_set_id: str
    z: int
    x: int
    y: int
    variable: str | None = None
    datetime: str | None = None
    elevation: int | None = None
    max_response_bytes: int | None = None


@dataclass(frozen=True, slots=True)
class ZarrTileResult:
    """Rendered Zarr tile bytes (200) or empty non-intersecting result (204)."""

    content: bytes
    content_type: Literal["image/png"] | None
    status_code: Literal[200, 204]
    request_url: str


@dataclass(frozen=True, slots=True)
class ZarrArrayMetadata:
    """Parsed Zarr v2 (``.zarray``) or v3 (``zarr.json``) array descriptor."""

    zarr_format: Literal[2, 3]
    shape: tuple[int, ...]
    chunks: tuple[int, ...]
    dtype: str
    compressor: str | None
    fill_value: Any
    order: Literal["C", "F"]
    dimension_names: tuple[str, ...]
    chunk_key_separator: Literal[".", "/"]
    chunk_key_prefix: str
    raw: Mapping[str, Any] = field(repr=False)
    byte_order: Literal["little", "big"] = "little"


@dataclass(frozen=True, slots=True)
class ZarrChunkRequest:
    """Coordinates and decoding metadata for reading one Zarr chunk."""

    coords: tuple[int, ...]
    array_path: str = ""
    metadata: ZarrArrayMetadata | None = None
    max_response_bytes: int | None = None


@dataclass(frozen=True, slots=True)
class ZarrChunkData:
    """Chunk bytes (decompressed when codec is known) with optional NumPy decoding."""

    content: bytes
    coords: tuple[int, ...]
    shape: tuple[int, ...] | None = None
    dtype: str | None = None
    order: Literal["C", "F"] = "C"
    compressor: str | None = None
    request_url: str = ""
    byte_order: Literal["little", "big"] = "little"

    def to_numpy(self) -> Any:
        """Decode this chunk into a NumPy ndarray (requires optional ``numpy``)."""
        return decode_zarr_chunk_numpy(self)


_V3_DTYPE_KIND_WIDTH: Mapping[str, tuple[str, int]] = {
    "bool": ("b", 1),
    "int8": ("i", 1),
    "uint8": ("u", 1),
    "int16": ("i", 2),
    "uint16": ("u", 2),
    "int32": ("i", 4),
    "uint32": ("u", 4),
    "int64": ("i", 8),
    "uint64": ("u", 8),
    "float16": ("f", 2),
    "float32": ("f", 4),
    "float64": ("f", 8),
}
_NUMERIC_V2_KIND_WIDTHS: Mapping[str, frozenset[int]] = {
    "b": frozenset({1}),
    "i": frozenset({1, 2, 4, 8}),
    "u": frozenset({1, 2, 4, 8}),
    "f": frozenset({2, 4, 8}),
}


def _resolve_numpy_dtype(dtype: str, byte_order: Literal["little", "big"]) -> str:
    spec = _V3_DTYPE_KIND_WIDTH.get(dtype)
    if spec is not None:
        kind, width = spec
        if width == 1:
            return f"|{kind}1"
        prefix = ">" if byte_order == "big" else "<"
        return f"{prefix}{kind}{width}"
    if len(dtype) == _V2_DTYPE_LEN and dtype[0] in {"<", ">", "|", "="} and dtype[2].isdigit():
        kind, width = dtype[1], int(dtype[2])
        if (dtype[0] != "|" or width == 1) and width in _NUMERIC_V2_KIND_WIDTHS.get(kind, frozenset()):
            return dtype
    raise HonuaZarrError("unsupported-dtype", f"Unsupported Zarr numeric dtype: {dtype!r}.")


def decode_zarr_chunk_numpy(chunk: ZarrChunkData) -> Any:
    """Decode raw Zarr chunk bytes into a shaped ``numpy.ndarray``."""
    try:
        np = importlib.import_module("numpy")
    except ImportError as exc:
        raise ImportError(
            "Decoding Zarr chunks requires the optional 'numpy' dependency. "
            "Install it with `pip install numpy`."
        ) from exc
    if not chunk.dtype:
        raise HonuaZarrError("invalid-request", "Chunk metadata must include a dtype to decode with NumPy.")
    resolved_dtype = _resolve_numpy_dtype(chunk.dtype, chunk.byte_order)
    try:
        array = np.frombuffer(chunk.content, dtype=np.dtype(resolved_dtype))
    except (TypeError, ValueError) as exc:
        raise HonuaZarrError("invalid-response", f"Failed to decode Zarr chunk buffer as {resolved_dtype!r}.") from exc
    if chunk.shape is None:
        return array
    if any(isinstance(dim, bool) or not isinstance(dim, int) or dim < 0 for dim in chunk.shape):
        raise HonuaZarrError("invalid-response", f"Invalid Zarr chunk shape: {chunk.shape!r}.")
    if array.size != math.prod(chunk.shape):
        raise HonuaZarrError(
            "invalid-response",
            f"Decoded element count ({array.size}) does not match shape {chunk.shape}.",
        )
    return array.reshape(chunk.shape, order=chunk.order)


_ZARR_V2 = 2
_ZARR_V3 = 3
_V2_DTYPE_LEN = 3
_SUPPORTED_V3_DTYPES = frozenset(
    {"bool", "int8", "uint8", "int16", "uint16", "int32", "uint32", "int64", "uint64", "float32", "float64"}
)
_V2_DTYPE_WIDTHS: Mapping[str, frozenset[int]] = {
    "b": frozenset({1}),
    "i": frozenset({1, 2, 4, 8}),
    "u": frozenset({1, 2, 4, 8}),
    "f": frozenset({4, 8}),
}


def _is_tile_dtype(dtype: str, zarr_format: int) -> bool:
    if zarr_format == _ZARR_V3:
        return dtype in _SUPPORTED_V3_DTYPES
    valid_prefix = zarr_format == _ZARR_V2 and len(dtype) == _V2_DTYPE_LEN and dtype[0] in {"<", "|", "="}
    if not valid_prefix or not dtype[2].isdigit():
        return False
    width = int(dtype[2])
    return (dtype[0] != "|" or width == 1) and width in _V2_DTYPE_WIDTHS.get(dtype[1], frozenset())


def _assess_variable(variable: ZarrVariableMetadata, zarr_format: int) -> list[ZarrMaturityFailure]:
    failures: list[ZarrMaturityFailure] = []
    axes = [name.lower() for name in variable.dimension_names]
    x_idx = next((i for i, n in enumerate(axes) if n in {"x", "lon", "longitude"}), -1)
    y_idx = next((i for i, n in enumerate(axes) if n in {"y", "lat", "latitude"}), -1)
    if x_idx < 0 or y_idx < 0 or max(x_idx, y_idx) >= len(variable.shape) or any(s == 0 for s in variable.shape):
        msg = f"Variable {variable.name!r} lacks non-empty X/Y axes."
        failures.append(ZarrMaturityFailure("no-tileable-variable", msg, variable.name))
    codec = variable.compressor.lower() if variable.compressor else None
    codec_ok = (codec is None and zarr_format in (_ZARR_V2, _ZARR_V3)) or (
        codec == "zlib" if zarr_format == _ZARR_V2 else codec == "gzip"
    )
    if not codec_ok:
        msg = f"Variable {variable.name!r} uses unsupported codec."
        failures.append(ZarrMaturityFailure("unsupported-codec", msg, variable.name))
    if not _is_tile_dtype(variable.data_type, zarr_format):
        msg = f"Variable {variable.name!r} uses unsupported dtype."
        failures.append(ZarrMaturityFailure("unsupported-dtype", msg, variable.name))
    dims_bad = (
        not variable.shape
        or len(variable.shape) != len(variable.chunks)
        or len(variable.dimension_names) != len(variable.shape)
    )
    if dims_bad:
        msg = f"Variable {variable.name!r} has mismatched dimensions."
        failures.append(ZarrMaturityFailure("ambiguous-dimensions", msg, variable.name))
    return failures


def assess_registration(registration: ZarrStoreRegistration, options: ZarrReadinessOptions) -> ZarrMaturityAssessment:
    """Assess whether a scanned Zarr registration is ready for server tile handoff."""
    failures: list[ZarrMaturityFailure] = []
    if registration.variables is None or registration.zarr_format is None:
        failures.append(ZarrMaturityFailure("metadata-pending", "Refresh the registration before requesting tiles."))
    else:
        if registration.srid is None or registration.srid <= 0 or options.tile_matrix_srid <= 0:
            msg = "Storage and tile matrix SRIDs must be positive."
            failures.append(ZarrMaturityFailure("missing-spatial-reference", msg))
        elif registration.srid != options.tile_matrix_srid:
            msg = f"Coverage EPSG:{registration.srid} does not match tile matrix EPSG:{options.tile_matrix_srid}."
            failures.append(ZarrMaturityFailure("spatial-reference-mismatch", msg))
        min_x, min_y, max_x, max_y = options.storage_extent
        if not all(math.isfinite(c) for c in options.storage_extent) or max_x <= min_x or max_y <= min_y:
            msg = "Storage extent must be finite and non-degenerate."
            failures.append(ZarrMaturityFailure("missing-spatial-extent", msg))
        fallback = registration.variables[0].name if registration.variables else None
        name = options.variable or registration.primary_variable or fallback
        selected = next((v for v in registration.variables if v.name == name), None)
        if selected is None:
            msg = "No tileable variable found in scanned metadata."
            failures.append(ZarrMaturityFailure("no-tileable-variable", msg))
        else:
            failures.extend(_assess_variable(selected, registration.zarr_format))
    is_pending = any(f.code == "metadata-pending" for f in failures)
    return ZarrMaturityAssessment(
        maturity="experimental",
        metadata="pending" if is_pending else "ready",
        server_tile_handoff="ready" if not failures else "unavailable",
        direct_object_store_read="unavailable",
        failures=tuple(failures),
    )


def assert_registration_ready(registration: ZarrStoreRegistration, options: ZarrReadinessOptions) -> None:
    """Raise :class:`HonuaZarrError` if the registration cannot serve tiles."""
    assessment = assess_registration(registration, options)
    if assessment.failures:
        first = assessment.failures[0]
        detail = {"variable": first.variable} if first.variable else None
        raise HonuaZarrError(first.code, first.message, detail)
