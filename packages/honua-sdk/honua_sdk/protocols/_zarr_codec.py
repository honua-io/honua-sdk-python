"""Pure request builders and response parsers for the Zarr datacube tile client."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal
from urllib.parse import quote, urlencode

from ._zarr_models import (
    HonuaZarrError,
    ZarrClientOptions,
    ZarrTileRequest,
)

ZARR_V2 = 2
ZARR_V3 = 3
HTTP_OK = 200
HTTP_NO_CONTENT = 204
_ASCII_CTRL_MAX = 31
_ASCII_DEL = 127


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
        max_tile_response_bytes=require_positive_int(opts.max_tile_response_bytes, "max_tile_response_bytes"),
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


