"""Pure request builders, response parsers, and chunk codecs for Zarr clients."""

from __future__ import annotations

import json
import zlib
from collections.abc import Mapping, Sequence
from typing import Any, Literal
from urllib.parse import quote, urlencode, urlsplit

from ._zarr_models import (
    HonuaZarrError,
    RegisterZarrStoreRequest,
    ZarrArrayMetadata,
    ZarrChunkData,
    ZarrChunkRequest,
    ZarrClientOptions,
    ZarrStoreRegistration,
    ZarrTileRequest,
    ZarrVariableMetadata,
)

ZARR_V2 = 2
ZARR_V3 = 3
HTTP_OK = 200
HTTP_NO_CONTENT = 204
HTTP_NOT_FOUND = 404
_ASCII_CTRL_MAX = 31
_ASCII_DEL = 127

_SUPPORTED_PROVIDERS = frozenset({"AwsS3", "AzureBlob", "Local"})
_V3_DATA_TYPES: Mapping[str, str] = {
    "|b1": "bool",
    "|i1": "int8",
    "|u1": "uint8",
    "<i2": "int16",
    "<u2": "uint16",
    "<i4": "int32",
    "<u4": "uint32",
    "<i8": "int64",
    "<u8": "uint64",
    "<f4": "float32",
    "<f8": "float64",
}
_KNOWN_V3_CODECS = frozenset({"gzip", "zlib", "blosc", "zstd"})


def require_positive_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise HonuaZarrError("invalid-request", f"{field_name} must be a positive integer.")
    return value


def require_non_negative_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise HonuaZarrError("invalid-request", f"{field_name} must be a non-negative integer.")
    return value


def require_text(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise HonuaZarrError("invalid-request", f"{field_name} must be a non-empty string.")
    return value.strip()


def normalize_versioned_path(value: str, field_name: str) -> str:
    path = require_text(value, field_name)
    has_ctrl = any(ord(ch) <= _ASCII_CTRL_MAX or ord(ch) == _ASCII_DEL for ch in path)
    if has_ctrl or any(ch in path for ch in "\\%?#"):
        raise HonuaZarrError("invalid-request", f"{field_name} contains disallowed path characters.")
    if any(seg in {".", ".."} for seg in path.split("/")) or not path.startswith("/api/v1/") or path.startswith("//"):
        raise HonuaZarrError("invalid-request", f"{field_name} must be a relative /api/v1/ path without dot segments.")
    return path.rstrip("/")


def normalize_client_options(options: ZarrClientOptions | None) -> ZarrClientOptions:
    opts = options or ZarrClientOptions()
    return ZarrClientOptions(
        admin_base_path=normalize_versioned_path(opts.admin_base_path, "admin_base_path"),
        datacube_base_path=normalize_versioned_path(opts.datacube_base_path, "datacube_base_path"),
        max_metadata_response_bytes=require_positive_int(
            opts.max_metadata_response_bytes, "max_metadata_response_bytes"
        ),
        max_tile_response_bytes=require_positive_int(opts.max_tile_response_bytes, "max_tile_response_bytes"),
        max_chunk_response_bytes=require_positive_int(opts.max_chunk_response_bytes, "max_chunk_response_bytes"),
    )


def build_register_payload(request: RegisterZarrStoreRequest) -> dict[str, Any]:
    root_path = require_text(request.root_path, "root_path")
    if root_path.startswith("/") or "\\" in root_path or ".." in root_path:
        raise HonuaZarrError("invalid-request", "root_path must be a relative key without traversal sequences.")
    if request.provider not in _SUPPORTED_PROVIDERS:
        raise HonuaZarrError("invalid-request", "provider must be AwsS3, AzureBlob, or Local.")
    payload: dict[str, Any] = {
        "layerId": require_non_negative_int(request.layer_id, "layer_id"),
        "name": require_text(request.name, "name"),
        "provider": request.provider,
        "bucket": require_text(request.bucket, "bucket"),
        "rootPath": root_path,
    }
    if request.description is not None:
        payload["description"] = request.description
    return payload


def build_tile_path(datacube_base_path: str, request: ZarrTileRequest) -> str:
    lid = require_non_negative_int(request.layer_id, "layer_id")
    matrix = quote(require_text(request.tile_matrix_set_id, "tile_matrix_set_id"), safe="")
    z = require_non_negative_int(request.z, "z")
    x = require_non_negative_int(request.x, "x")
    y = require_non_negative_int(request.y, "y")
    query: list[tuple[str, str]] = []
    if request.variable is not None:
        query.append(("variable", require_text(request.variable, "variable")))
    if request.datetime is not None:
        query.append(("datetime", require_text(request.datetime, "datetime")))
    if request.elevation is not None:
        query.append(("elevation", str(require_non_negative_int(request.elevation, "elevation"))))
    suffix = f"?{urlencode(query)}" if query else ""
    return f"{datacube_base_path}/{lid}/tiles/{matrix}/{z}/{x}/{y}{suffix}"


def _resp_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise HonuaZarrError("invalid-response", f"{field_name} must be an integer.")
    return value


def _resp_text(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise HonuaZarrError("invalid-response", f"{field_name} must be a non-empty string.")
    return value.strip()


def _resp_opt_text(value: Any, field_name: str) -> str | None:
    if value is not None and not isinstance(value, str):
        raise HonuaZarrError("invalid-response", f"{field_name} must be a string or null.")
    return value


def _parse_variable(raw: Any, zarr_format: int | None) -> ZarrVariableMetadata:
    if not isinstance(raw, Mapping):
        raise HonuaZarrError("invalid-response", "Zarr variable entry must be an object.")
    shape, chunks, dims = raw.get("shape"), raw.get("chunks"), raw.get("dimensionNames")
    if not isinstance(shape, list) or any(isinstance(v, bool) or not isinstance(v, int) or v < 0 for v in shape):
        raise HonuaZarrError("invalid-response", "variable.shape must be a list of non-negative integers.")
    if not isinstance(chunks, list) or any(isinstance(v, bool) or not isinstance(v, int) or v <= 0 for v in chunks):
        raise HonuaZarrError("invalid-response", "variable.chunks must be a list of positive integers.")
    if not isinstance(dims, list) or any(not isinstance(v, str) or not v.strip() for v in dims):
        raise HonuaZarrError("invalid-response", "variable.dimensionNames must be a list of non-empty strings.")
    raw_dtype = _resp_text(raw.get("dataType"), "variable.dataType")
    dtype = _V3_DATA_TYPES.get(raw_dtype, raw_dtype) if zarr_format == ZARR_V3 else raw_dtype
    return ZarrVariableMetadata(
        name=_resp_text(raw.get("name"), "variable.name"),
        shape=tuple(shape),
        chunks=tuple(chunks),
        data_type=dtype,
        compressor=_resp_opt_text(raw.get("compressor"), "variable.compressor"),
        dimension_names=tuple(dims),
    )


def parse_registration(raw: Any) -> ZarrStoreRegistration:
    if not isinstance(raw, Mapping):
        raise HonuaZarrError("invalid-response", "Zarr registration response must be an object.")
    provider = raw.get("provider")
    if provider not in _SUPPORTED_PROVIDERS:
        raise HonuaZarrError("invalid-response", "provider must be AwsS3, AzureBlob, or Local.")
    fmt = None if raw.get("zarrFormat") is None else _resp_int(raw.get("zarrFormat"), "zarrFormat")
    if fmt is not None and fmt not in (ZARR_V2, ZARR_V3):
        raise HonuaZarrError("unsupported-version", f"Zarr v{fmt} is outside the supported server contract.")
    raw_vars = raw.get("variables")
    if raw_vars is not None and not isinstance(raw_vars, list):
        raise HonuaZarrError("invalid-response", "variables must be an array or null.")
    srid = None if raw.get("srid") is None else _resp_int(raw.get("srid"), "srid")
    var_count = None if raw.get("variableCount") is None else _resp_int(raw.get("variableCount"), "variableCount")
    return ZarrStoreRegistration(
        id=_resp_int(raw.get("id"), "id"),
        layer_id=_resp_int(raw.get("layerId"), "layerId"),
        name=_resp_text(raw.get("name"), "name"),
        description=_resp_opt_text(raw.get("description"), "description"),
        provider=provider,
        bucket=_resp_text(raw.get("bucket"), "bucket"),
        root_path=_resp_text(raw.get("rootPath"), "rootPath"),
        zarr_format=fmt,  # type: ignore[arg-type]
        srid=srid,
        variable_count=var_count,
        primary_variable=_resp_opt_text(raw.get("primaryVariable"), "primaryVariable"),
        variables=None if raw_vars is None else tuple(_parse_variable(item, fmt) for item in raw_vars),
        metadata_scanned_at=_resp_opt_text(raw.get("metadataScannedAt"), "metadataScannedAt"),
        created_at=_resp_text(raw.get("createdAt"), "createdAt"),
    )


def parse_registration_list(raw: Any) -> tuple[ZarrStoreRegistration, ...]:
    if not isinstance(raw, list):
        raise HonuaZarrError("invalid-response", "Zarr list response must be a JSON array.")
    return tuple(parse_registration(item) for item in raw)


def enforce_byte_limit(content: bytes, declared_length: str | None, limit: int) -> bytes:
    if declared_length is not None:
        try:
            parsed = int(declared_length)
        except ValueError as exc:
            raise HonuaZarrError("invalid-response", "Zarr response has a non-integer Content-Length.") from exc
        if parsed < 0:
            raise HonuaZarrError("invalid-response", "Zarr response has a negative Content-Length.")
        if parsed > limit:
            msg = f"Zarr response exceeded {limit}-byte limit."
            raise HonuaZarrError("response-too-large", msg, {"limit": limit, "received": parsed})
    if len(content) > limit:
        msg = f"Zarr response exceeded {limit}-byte limit."
        raise HonuaZarrError("response-too-large", msg, {"limit": limit, "received": len(content)})
    return content


def parse_json_bytes(content: bytes, limit: int) -> Any:
    enforce_byte_limit(content, None, limit)
    try:
        return json.loads(content.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HonuaZarrError("invalid-response", "Zarr endpoint returned invalid JSON.") from exc


def _require_seq(value: Any, field_name: str) -> Sequence[Any]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise HonuaZarrError("invalid-response", f"{field_name} must be a sequence.")
    return value


def _parse_v3_chunk_key_encoding(raw_enc: Any) -> tuple[Literal[".", "/"], str]:
    if not isinstance(raw_enc, Mapping):
        return "/", "c/"
    enc_name = raw_enc.get("name", "default")
    raw_cfg = raw_enc.get("configuration")
    enc_cfg: Mapping[str, Any] = raw_cfg if isinstance(raw_cfg, Mapping) else {}
    if enc_name == "default":
        sep: Literal[".", "/"] = "." if enc_cfg.get("separator") == "." else "/"
        return sep, f"c{sep}"
    if enc_name == "v2":
        sep_v2: Literal[".", "/"] = "/" if enc_cfg.get("separator") == "/" else "."
        return sep_v2, ""
    raise HonuaZarrError("invalid-response", f"Unsupported Zarr v3 chunk_key_encoding: {enc_name!r}.")


def _parse_v3_byte_order(codecs: list[Any]) -> Literal["little", "big"]:
    for codec in codecs:
        if isinstance(codec, Mapping) and codec.get("name") == "bytes":
            cfg = codec.get("configuration")
            endian = cfg.get("endian", "little") if isinstance(cfg, Mapping) else "little"
            if endian == "big":
                return "big"
            if endian == "little":
                return "little"
            raise HonuaZarrError("unsupported-codec", f"Unsupported Zarr v3 bytes codec endianness: {endian!r}.")
    return "little"


def _parse_v3_array_metadata(raw: Mapping[str, Any]) -> ZarrArrayMetadata:
    if raw.get("node_type") != "array":
        raise HonuaZarrError("invalid-response", "Zarr v3 metadata node_type must be 'array'.")
    grid = raw.get("chunk_grid")
    cfg = grid.get("configuration") if isinstance(grid, Mapping) else None
    raw_codecs = raw.get("codecs")
    codecs = raw_codecs if isinstance(raw_codecs, list) else []
    dims = raw.get("dimension_names")
    compressor = next(
        (str(c["name"]) for c in codecs if isinstance(c, Mapping) and c.get("name") in _KNOWN_V3_CODECS),
        None,
    )
    chunk_shape = cfg.get("chunk_shape") if isinstance(cfg, Mapping) else None
    sep, prefix = _parse_v3_chunk_key_encoding(raw.get("chunk_key_encoding"))
    return ZarrArrayMetadata(
        zarr_format=3,
        shape=tuple(_resp_int(v, "shape") for v in _require_seq(raw.get("shape"), "shape")),
        chunks=tuple(_resp_int(v, "chunk_shape") for v in _require_seq(chunk_shape, "chunk_shape")),
        dtype=_resp_text(raw.get("data_type"), "data_type"),
        compressor=compressor,
        fill_value=raw.get("fill_value"),
        order="C",
        dimension_names=tuple(str(d) for d in dims) if isinstance(dims, list) else (),
        chunk_key_separator=sep,
        chunk_key_prefix=prefix,
        raw=dict(raw),
        byte_order=_parse_v3_byte_order(codecs),
    )


def parse_array_metadata(raw: Mapping[str, Any]) -> ZarrArrayMetadata:
    fmt = raw.get("zarr_format")
    if fmt == ZARR_V2:
        comp = raw.get("compressor")
        return ZarrArrayMetadata(
            zarr_format=2,
            shape=tuple(_resp_int(v, "shape") for v in _require_seq(raw.get("shape"), "shape")),
            chunks=tuple(_resp_int(v, "chunks") for v in _require_seq(raw.get("chunks"), "chunks")),
            dtype=_resp_text(raw.get("dtype"), "dtype"),
            compressor=str(comp.get("id")) if isinstance(comp, Mapping) and comp.get("id") else None,
            fill_value=raw.get("fill_value"),
            order="F" if raw.get("order") == "F" else "C",
            dimension_names=(),
            chunk_key_separator="/" if raw.get("dimension_separator") == "/" else ".",
            chunk_key_prefix="",
            raw=dict(raw),
        )
    if fmt == ZARR_V3:
        return _parse_v3_array_metadata(raw)
    raise HonuaZarrError("unsupported-version", f"Unsupported Zarr array metadata format: {fmt!r}.")


def metadata_candidates(zarr_format: Literal[2, 3] | None) -> tuple[str, ...]:
    if zarr_format == ZARR_V3:
        return ("zarr.json",)
    if zarr_format == ZARR_V2:
        return (".zarray",)
    return ("zarr.json", ".zarray")


def _reject_unsafe_path(value: str, field_name: str) -> None:
    has_ctrl = any(ord(ch) <= _ASCII_CTRL_MAX or ord(ch) == _ASCII_DEL for ch in value)
    if has_ctrl or any(ch in value for ch in "\\?#"):
        raise HonuaZarrError("invalid-request", f"{field_name} contains disallowed characters.")
    if any(seg in {".", ".."} for seg in value.split("/") if seg):
        raise HonuaZarrError("invalid-request", f"{field_name} must not contain traversal segments.")


def build_array_subpath(store_path: str, array_path: str, leaf: str) -> str:
    base, rel = require_text(store_path, "store_path").rstrip("/"), array_path.strip("/")
    if base.startswith(("http://", "https://")):
        parts = urlsplit(base)
        if parts.username is not None or parts.password is not None:
            raise HonuaZarrError("invalid-request", "store_path URL must not embed credentials.")
        _reject_unsafe_path(parts.path, "store_path")
        if parts.query or parts.fragment:
            raise HonuaZarrError("invalid-request", "store_path URL must not include query or fragment.")
    else:
        _reject_unsafe_path(base, "store_path")
    _reject_unsafe_path(rel, "array_path")
    return f"{base}/{rel}/{leaf}" if rel else f"{base}/{leaf}"


def build_chunk_key(request: ZarrChunkRequest) -> str:
    if not request.coords or any(isinstance(c, bool) or not isinstance(c, int) or c < 0 for c in request.coords):
        raise HonuaZarrError("invalid-request", "chunk coords must be a non-empty tuple of non-negative integers.")
    meta = request.metadata
    sep = meta.chunk_key_separator if meta is not None else "."
    return f"{meta.chunk_key_prefix if meta is not None else ''}{sep.join(str(c) for c in request.coords)}"


def decompress_chunk_bytes(raw_bytes: bytes, compressor: str | None, limit: int) -> bytes:
    if compressor is None or compressor.lower() in {"none", "bytes"}:
        return raw_bytes
    codec = compressor.lower()
    if codec not in {"zlib", "gzip"}:
        raise HonuaZarrError("unsupported-codec", f"Unsupported Zarr chunk codec: {compressor!r}.")
    decomp = zlib.decompressobj() if codec == "zlib" else zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        output = decomp.decompress(raw_bytes, limit + 1)
    except zlib.error as exc:
        raise HonuaZarrError("invalid-response", f"Failed to decompress {codec} Zarr chunk.") from exc
    if len(output) > limit or decomp.unconsumed_tail:
        raise HonuaZarrError("response-too-large", f"Decompressed Zarr chunk exceeded {limit}-byte ceiling.")
    return output


def parse_tile_response(
    status_code: int, headers: Mapping[str, str], content: bytes
) -> tuple[bytes, Literal["image/png"] | None, Literal[200, 204]]:
    if status_code == HTTP_NO_CONTENT:
        return b"", None, 204
    if status_code != HTTP_OK:
        msg = "Zarr tile endpoint returned an unexpected status."
        raise HonuaZarrError("invalid-response", msg, {"status": status_code})
    ctype = headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if ctype != "image/png":
        msg = "Zarr tile endpoint did not return image/png."
        raise HonuaZarrError("invalid-response", msg, {"content_type": ctype or None})
    return content, "image/png", 200


def build_chunk_result(
    request: ZarrChunkRequest, payload_and_limit: tuple[bytes, int], request_url: str
) -> ZarrChunkData:
    raw_bytes, limit = payload_and_limit
    meta = request.metadata
    payload = decompress_chunk_bytes(raw_bytes, meta.compressor if meta else None, limit)
    return ZarrChunkData(
        content=payload,
        coords=request.coords,
        shape=meta.chunks if meta else None,
        dtype=meta.dtype if meta else None,
        order=meta.order if meta else "C",
        compressor=meta.compressor if meta else None,
        request_url=request_url,
        byte_order=meta.byte_order if meta else "little",
    )
