"""Pure request builders, response parsers, and chunk codecs for Zarr clients."""

from __future__ import annotations

import json
import zlib
from collections.abc import Mapping, Sequence
from typing import Any, Literal
from urllib.parse import quote, urlencode, urlsplit

from ._zarr_models import (
    HonuaZarrError,
    ZarrArrayMetadata,
    ZarrChunkData,
    ZarrChunkRequest,
    ZarrClientOptions,
    ZarrTileRequest,
)

ZARR_V2 = 2
ZARR_V3 = 3
HTTP_OK = 200
HTTP_NO_CONTENT = 204
HTTP_NOT_FOUND = 404
_ASCII_CTRL_MAX = 31
_ASCII_DEL = 127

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
        datacube_base_path=normalize_versioned_path(opts.datacube_base_path, "datacube_base_path"),
        max_metadata_response_bytes=require_positive_int(
            opts.max_metadata_response_bytes, "max_metadata_response_bytes"
        ),
        max_tile_response_bytes=require_positive_int(opts.max_tile_response_bytes, "max_tile_response_bytes"),
        max_chunk_response_bytes=require_positive_int(opts.max_chunk_response_bytes, "max_chunk_response_bytes"),
    )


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


def validate_content_length(declared_length: str | None, limit: int) -> None:
    if declared_length is None:
        return
    try:
        parsed = int(declared_length)
    except ValueError as exc:
        raise HonuaZarrError("invalid-response", "Zarr response has a non-integer Content-Length.") from exc
    if parsed < 0:
        raise HonuaZarrError("invalid-response", "Zarr response has a negative Content-Length.")
    if parsed > limit:
        msg = f"Zarr response exceeded {limit}-byte limit."
        raise HonuaZarrError("response-too-large", msg, {"limit": limit, "received": parsed})


def enforce_byte_limit(content: bytes, declared_length: str | None, limit: int) -> bytes:
    validate_content_length(declared_length, limit)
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
        if len(output) <= limit:
            output += decomp.flush(limit + 1 - len(output))
    except zlib.error as exc:
        raise HonuaZarrError("invalid-response", f"Failed to decompress {codec} Zarr chunk.") from exc
    if len(output) > limit or decomp.unconsumed_tail:
        raise HonuaZarrError("response-too-large", f"Decompressed Zarr chunk exceeded {limit}-byte ceiling.")
    if not decomp.eof:
        raise HonuaZarrError("invalid-response", f"Truncated {codec} Zarr chunk stream.")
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
