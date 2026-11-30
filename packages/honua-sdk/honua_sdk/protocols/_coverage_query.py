"""Query builders and request validation for OGC API Coverages and WCS 2.0."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from honua_sdk._http import _encode_path_segment

from ._base import FeatureId, Params, _params
from ._coverage_models import (
    DEFAULT_COVERAGE_MAX_BYTES,
    CoverageAxisSubset,
    CoverageRequest,
    CoverageScalar,
    WcsCapabilitiesRequest,
    WcsGetCoverageRequest,
)

_MAX_SCALE_SIZE = 8192
_BBOX_LENGTH = 4
_AXIS_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]*$")

_OGC_COVERAGE_FORMATS: Mapping[str, tuple[str, str]] = {
    "image/tiff": ("geotiff", "image/tiff"),
    "geotiff": ("geotiff", "image/tiff"),
    "tiff": ("geotiff", "image/tiff"),
    "image/png": ("png", "image/png"),
    "png": ("png", "image/png"),
}

_WCS_FORMATS: Mapping[str, str] = {
    "image/tiff": "image/tiff",
    "geotiff": "image/tiff",
    "tiff": "image/tiff",
    "image/png": "image/png",
    "png": "image/png",
    "image/jpeg": "image/jpeg",
    "jpeg": "image/jpeg",
    "jpg": "image/jpeg",
}


def _require_identifier(value: FeatureId, label: str) -> str:
    text = str(value).strip()
    if not text:
        raise ValueError(f"{label} cannot be empty.")
    return text


def _require_axis(axis: str) -> str:
    cleaned = _require_identifier(axis, "axis")
    if not _AXIS_NAME_RE.match(cleaned):
        raise ValueError(f"Invalid coverage axis name: {cleaned!r}.")
    return cleaned


def _positive_number(value: float, label: str) -> float:
    if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{label} must be a positive finite number.")
    return float(value)


def _positive_scale_int(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0 or value > _MAX_SCALE_SIZE:
        raise ValueError(f"Scale sizes must be integers from 1 through {_MAX_SCALE_SIZE}.")
    return value


def _positive_byte_limit(value: int | None) -> int:
    limit = DEFAULT_COVERAGE_MAX_BYTES if value is None else value
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        raise ValueError("max_response_bytes must be a positive integer.")
    return limit


def _format_bbox(bbox: Sequence[float], label: str) -> str:
    if len(bbox) != _BBOX_LENGTH:
        raise ValueError(f"{label} must contain exactly four finite numbers.")
    vals = [float(v) for v in bbox]
    if any(not math.isfinite(v) for v in vals):
        raise ValueError(f"{label} must contain four finite numbers.")
    return ",".join(f"{v:g}" if v == int(v) else str(v) for v in vals)


def _serialize_scalar(value: CoverageScalar) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if not math.isfinite(value):
            raise ValueError("Axis bounds must be finite numbers.")
        return str(value)
    text = str(value)
    if not text.strip():
        raise ValueError("Axis bounds cannot be empty.")
    return json.dumps(text)


def _serialize_subset(subset: CoverageAxisSubset) -> str:
    axis = _require_axis(subset.axis)
    low = _serialize_scalar(subset.low)
    if subset.high is None:
        return f"{axis}({low})"
    return f"{axis}({low},{_serialize_scalar(subset.high)})"


def _serialize_axis_map(
    values: Mapping[str, Any],
    validator: Callable[[Any], Any],
) -> str:
    if not values:
        raise ValueError("Axis scale mapping cannot be empty.")
    return ",".join(f"{_require_axis(axis)}({validator(raw_val)})" for axis, raw_val in values.items())


def _ogc_scaling_params(request: CoverageRequest) -> dict[str, Any]:
    scaling_count = sum(
        item is not None for item in (request.resolution, request.scale_factor, request.scale_size)
    )
    if scaling_count > 1:
        raise ValueError("Choose only one coverage scaling method (resolution, scale_factor, or scale_size).")
    result: dict[str, Any] = {}
    if request.resolution is not None:
        res_vals = (request.resolution,) if isinstance(request.resolution, (int, float)) else request.resolution
        result["resolution"] = ",".join(str(_positive_number(float(v), "resolution")) for v in res_vals)
    if request.scale_factor is not None:
        result["scale-factor"] = str(_positive_number(request.scale_factor, "scale_factor"))
    if request.scale_size is not None:
        w = _positive_scale_int(request.scale_size.width)
        h = _positive_scale_int(request.scale_size.height)
        result["scale-size"] = f"x({w}),y({h})"
    return result


def build_ogc_coverage_query(request: CoverageRequest) -> tuple[dict[str, Any], str, int]:
    """Validate an OGC API Coverages request and return ``(params, accept, max_bytes)``."""
    has_bounds = any(
        (
            request.bbox is not None,
            bool(request.subsets),
            request.scale_size is not None,
            request.scale_factor is not None,
            request.resolution is not None,
        )
    )
    if not request.allow_full_coverage and not has_bounds:
        raise ValueError(
            "Coverage downloads require bbox, subsets, or scaling bounds. "
            "Set allow_full_coverage=True for an intentional full-coverage download."
        )
    fmt_key = request.response_format.strip().lower()
    if fmt_key not in _OGC_COVERAGE_FORMATS:
        raise ValueError(f"Unsupported OGC coverage format: {request.response_format!r}.")
    token, accept = _OGC_COVERAGE_FORMATS[fmt_key]
    params: dict[str, Any] = {"f": token}
    if request.bbox is not None:
        params["bbox"] = _format_bbox(request.bbox, "bbox")
    if request.bbox_crs is not None:
        params["bbox-crs"] = request.bbox_crs
    if request.output_crs is not None:
        params["crs"] = request.output_crs
    if request.subsets:
        params["subset"] = [_serialize_subset(item) for item in request.subsets]
    if request.datetime is not None:
        params["datetime"] = request.datetime
    if request.properties:
        params["properties"] = ",".join(_require_identifier(p, "property") for p in request.properties)
    params.update(_ogc_scaling_params(request))
    return (_params(params, request.extra_params), accept, _positive_byte_limit(request.max_response_bytes))


def resolve_wcs_path(service_id: str, base_path: str | None) -> str:
    """Resolve the WCS 2.0 KVP endpoint path for *service_id* or an explicit *base_path*."""
    if base_path is None:
        return f"/ogc/services/{_encode_path_segment(_require_identifier(service_id, 'service_id'))}/wcs"
    cleaned = base_path.strip()
    if not cleaned or cleaned.startswith(("http://", "https://", "//")):
        raise ValueError("base_path must be a relative same-origin path (e.g. '/ogc/services/7/wcs').")
    return cleaned if cleaned.startswith("/") else f"/{cleaned}"


def build_wcs_capabilities_query(request: WcsCapabilitiesRequest | None, version: str = "2.0.1") -> dict[str, Any]:
    """Build query parameters for WCS 2.0.1 ``GetCapabilities``."""
    req = request or WcsCapabilitiesRequest()
    params: dict[str, Any] = {"SERVICE": "WCS", "VERSION": version, "REQUEST": "GetCapabilities"}
    if req.accept_versions:
        params["ACCEPTVERSIONS"] = ",".join(req.accept_versions)
    if req.sections:
        params["SECTIONS"] = ",".join(req.sections)
    if req.accept_formats:
        params["ACCEPTFORMATS"] = ",".join(req.accept_formats)
    return _params(params, req.extra_params)


def build_wcs_describe_query(
    coverage_ids: str | Sequence[str],
    extra_params: Params = None,
    version: str = "2.0.1",
) -> dict[str, Any]:
    """Build query parameters for WCS 2.0.1 ``DescribeCoverage``."""
    ids = [coverage_ids] if isinstance(coverage_ids, str) else list(coverage_ids)
    if not ids:
        raise ValueError("DescribeCoverage requires at least one coverage ID.")
    cleaned = [_require_identifier(item, "coverage_id") for item in ids]
    params: dict[str, Any] = {
        "SERVICE": "WCS",
        "VERSION": version,
        "REQUEST": "DescribeCoverage",
        "COVERAGEID": ",".join(cleaned),
    }
    return _params(params, extra_params)


def _wcs_scaling_params(request: WcsGetCoverageRequest) -> dict[str, Any]:
    methods = sum(
        bool(v)
        for v in (
            request.scale_size is not None,
            request.scale_factor is not None,
            request.scale_axes is not None,
            bool(request.scale_extent),
        )
    )
    if methods > 1:
        raise ValueError("Choose only one WCS scaling method (scale_size, scale_factor, scale_axes, or scale_extent).")
    result: dict[str, Any] = {}
    if request.scale_size is not None:
        result["SCALESIZE"] = _serialize_axis_map(request.scale_size, _positive_scale_int)
    if request.scale_factor is not None:
        result["SCALEFACTOR"] = str(_positive_number(request.scale_factor, "scale_factor"))
    if request.scale_axes is not None:
        result["SCALEAXES"] = _serialize_axis_map(request.scale_axes, lambda val: _positive_number(float(val), "scale"))
    if request.scale_extent:
        result["SCALEEXTENT"] = ",".join(_serialize_subset(item) for item in request.scale_extent)
    return result


def _validate_wcs_get_coverage(request: WcsGetCoverageRequest) -> str:
    has_bounds = any(
        (
            request.bbox is not None,
            bool(request.subsets),
            request.scale_size is not None,
            request.scale_factor is not None,
            request.scale_axes is not None,
            bool(request.scale_extent),
        )
    )
    if not request.allow_full_coverage and not has_bounds:
        raise ValueError(
            "WCS GetCoverage requires bbox, subsets, or scaling bounds. "
            "Set allow_full_coverage=True for an intentional full-coverage download."
        )
    if request.bbox is not None and request.subsets:
        raise ValueError("WCS BBOX and SUBSET are mutually exclusive.")
    if request.bbox_crs and request.subsetting_crs and request.bbox_crs != request.subsetting_crs:
        raise ValueError("WCS BBOXCRS and SUBSETTINGCRS must match when both are supplied.")
    fmt_key = request.response_format.strip().lower()
    if fmt_key not in _WCS_FORMATS:
        raise ValueError(f"Unsupported WCS coverage format: {request.response_format!r}.")
    return _WCS_FORMATS[fmt_key]


def build_wcs_get_coverage_query(
    coverage_id: str,
    request: WcsGetCoverageRequest,
    version: str = "2.0.1",
) -> tuple[dict[str, Any], str, int]:
    """Validate a WCS 2.0.1 ``GetCoverage`` request and return ``(params, accept, max_bytes)``."""
    media_type = _validate_wcs_get_coverage(request)
    params: dict[str, Any] = {
        "SERVICE": "WCS",
        "VERSION": version,
        "REQUEST": "GetCoverage",
        "COVERAGEID": _require_identifier(coverage_id, "coverage_id"),
        "FORMAT": media_type,
    }
    if request.bbox is not None:
        params["BBOX"] = _format_bbox(request.bbox, "BBOX")
    if request.bbox_crs is not None:
        params["BBOXCRS"] = request.bbox_crs
    if request.subsets:
        params["SUBSET"] = [_serialize_subset(item) for item in request.subsets]
    if request.subsetting_crs is not None:
        params["SUBSETTINGCRS"] = request.subsetting_crs
    if request.output_crs is not None:
        params["OUTPUTCRS"] = request.output_crs
    if request.range_subset:
        params["RANGESUBSET"] = ",".join(_require_identifier(r, "range_subset") for r in request.range_subset)
    params.update(_wcs_scaling_params(request))
    if request.interpolation is not None:
        params["INTERPOLATION"] = request.interpolation
    if request.datetime is not None:
        params["DATETIME"] = request.datetime
    return (_params(params, request.extra_params), media_type, _positive_byte_limit(request.max_response_bytes))
