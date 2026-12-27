"""OGC API - Environmental Data Retrieval (EDR) protocol clients."""

from __future__ import annotations

import importlib
import math
from collections.abc import Mapping, Sequence
from typing import Any

from honua_sdk._http import encode_path_segment, to_http_error
from honua_sdk._responses import parse_json_response_body

from ._base import JsonObject, Params, _AsyncProtocol, _SyncProtocol

_HTTP_NO_CONTENT = 204
_HTTP_ERROR_MIN = 400
_BBOX_LEN = 4
_COORD_PAIR_LEN = 2


def _finite_real(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _format_coords(coords: str | Sequence[float]) -> str:
    if isinstance(coords, str):
        stripped = coords.strip()
        if not stripped:
            raise ValueError("EDR coords WKT must be non-empty.")
        return stripped
    parsed = [_finite_real(v) for v in coords] if len(coords) == _COORD_PAIR_LEN else []
    if len(parsed) != _COORD_PAIR_LEN or parsed[0] is None or parsed[1] is None:
        raise ValueError("EDR coords sequence must be a finite (lon, lat) pair.")
    return f"POINT({parsed[0]:.15g} {parsed[1]:.15g})"


def _format_bbox(bbox: str | Sequence[float]) -> str:
    if isinstance(bbox, str):
        stripped = bbox.strip()
        if not stripped:
            raise ValueError("EDR bbox must be non-empty.")
        return stripped
    parsed = [_finite_real(v) for v in bbox] if len(bbox) == _BBOX_LEN else []
    if len(parsed) != _BBOX_LEN or any(v is None for v in parsed):
        raise ValueError("EDR bbox sequence must be 4 finite numbers (min_lon, min_lat, max_lon, max_lat).")
    return ",".join(f"{v:.15g}" for v in parsed if v is not None)


def _position_params(
    coords: str | Sequence[float],
    options: Mapping[str, Any],
) -> dict[str, str]:
    params: dict[str, str] = {"coords": _format_coords(coords)}
    for wire, key in (
        ("datetime", "datetime"),
        ("parameter-name", "parameter_name"),
        ("crs", "crs"),
        ("f", "f"),
    ):
        val = options.get(key)
        if val is not None:
            params[wire] = str(val)
    extra = options.get("extra_params")
    if isinstance(extra, Mapping):
        for k, v in extra.items():
            if v is not None:
                params[str(k)] = str(v)
    return params


def _cube_params(
    bbox: str | Sequence[float],
    options: Mapping[str, Any],
) -> dict[str, str]:
    params: dict[str, str] = {"bbox": _format_bbox(bbox)}
    for wire, key in (
        ("datetime", "datetime"),
        ("parameter-name", "parameter_name"),
        ("resolution-x", "resolution_x"),
        ("crs", "crs"),
        ("f", "f"),
    ):
        val = options.get(key)
        if val is not None:
            params[wire] = str(val)
    extra = options.get("extra_params")
    if isinstance(extra, Mapping):
        for k, v in extra.items():
            if v is not None:
                params[str(k)] = str(v)
    return params


def _parse_coverage_response(response: Any) -> JsonObject | None:
    if response.status_code == _HTTP_NO_CONTENT:
        return None
    if response.status_code >= _HTTP_ERROR_MIN:
        raise to_http_error(response)
    return parse_json_response_body(response)


def coverage_to_rows(coverage: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Flatten a CoverageJSON ``Coverage`` point time-series into row dictionaries."""
    domain = coverage.get("domain")
    ranges = coverage.get("ranges")
    parameters = coverage.get("parameters")
    if not isinstance(domain, Mapping) or not isinstance(ranges, Mapping):
        raise ValueError("Expected a CoverageJSON Coverage mapping with 'domain' and 'ranges'.")
    axes = domain.get("axes")
    if not isinstance(axes, Mapping):
        return []
    t_axis = axes.get("t")
    raw_t_values = t_axis.get("values") if isinstance(t_axis, Mapping) else None
    t_values = list(raw_t_values) if isinstance(raw_t_values, list) else ([] if isinstance(t_axis, Mapping) else [None])
    param_meta = parameters if isinstance(parameters, Mapping) else {}
    rows: list[dict[str, Any]] = []
    for idx, timestamp in enumerate(t_values):
        row: dict[str, Any] = {}
        if timestamp is not None:
            row["time"] = timestamp
        for name, data in ranges.items():
            if not isinstance(data, Mapping):
                continue
            vals = data.get("values")
            if isinstance(vals, list) and idx < len(vals):
                row[name] = vals[idx]
            meta = param_meta.get(name)
            raw_unit = meta.get("unit") if isinstance(meta, Mapping) else None
            unit = raw_unit.get("symbol") if isinstance(raw_unit, Mapping) else None
            if isinstance(unit, str):
                row[f"{name}_unit"] = unit
        rows.append(row)
    return rows


def coverage_to_xarray(coverage: Mapping[str, Any]) -> Any:
    """Convert a CoverageJSON ``Coverage`` grid or series into an ``xarray.Dataset``."""
    try:
        xr = importlib.import_module("xarray")
    except ModuleNotFoundError as exc:
        raise ImportError(
            "Converting CoverageJSON to xarray requires the optional raster dependencies. "
            'Install them with: pip install "honua-sdk[raster]"'
        ) from exc
    domain = coverage.get("domain")
    ranges = coverage.get("ranges")
    parameters = coverage.get("parameters")
    if not isinstance(domain, Mapping) or not isinstance(ranges, Mapping):
        raise ValueError("Expected a CoverageJSON Coverage mapping with 'domain' and 'ranges'.")
    axes = domain.get("axes")
    coords: dict[str, Any] = {}
    if isinstance(axes, Mapping):
        for axis_name, axis in axes.items():
            if isinstance(axis, Mapping) and isinstance(axis.get("values"), list):
                coords[axis_name] = list(axis["values"])
    param_meta = parameters if isinstance(parameters, Mapping) else {}
    data_vars: dict[str, Any] = {}
    for name, data in ranges.items():
        if not isinstance(data, Mapping):
            continue
        axis_names = tuple(data.get("axisNames", ()))
        shape = tuple(data.get("shape", ()))
        values = list(data.get("values", ()))
        if shape and len(shape) > 1:
            np = importlib.import_module("numpy")
            arr: Any = np.asarray(values).reshape(shape)
        else:
            arr = values
        meta = param_meta.get(name)
        attrs = dict(meta) if isinstance(meta, Mapping) else {}
        data_vars[name] = (axis_names, arr, attrs)
    return xr.Dataset(data_vars, coords=coords)


class EdrClient(_SyncProtocol):
    """Synchronous OGC API - Environmental Data Retrieval (EDR) client rooted at ``/edr``."""

    root = "/edr"

    def landing_page(self) -> JsonObject:
        return self._json("GET", self.root)

    def conformance(self) -> JsonObject:
        return self._json("GET", f"{self.root}/conformance")

    def collections(self) -> JsonObject:
        return self._json("GET", f"{self.root}/collections")

    def collection(self, collection_id: str) -> JsonObject:
        return self._json("GET", f"{self.root}/collections/{encode_path_segment(collection_id)}")

    def position(
        self,
        collection_id: str,
        coords: str | Sequence[float],
        **options: Any,
    ) -> JsonObject | None:
        """Query a point or multipoint time-series as CoverageJSON (``None`` on 204)."""
        path = f"{self.root}/collections/{encode_path_segment(collection_id)}/position"
        response = self.client._request("GET", path, params=_position_params(coords, options))
        return _parse_coverage_response(response)

    def cube(
        self,
        collection_id: str,
        bbox: str | Sequence[float],
        **options: Any,
    ) -> JsonObject | None:
        """Query a bounded grid subset as CoverageJSON (``None`` on 204)."""
        path = f"{self.root}/collections/{encode_path_segment(collection_id)}/cube"
        response = self.client._request("GET", path, params=_cube_params(bbox, options))
        return _parse_coverage_response(response)


class AsyncEdrClient(_AsyncProtocol):
    """Asynchronous OGC API - Environmental Data Retrieval (EDR) client rooted at ``/edr``."""

    root = "/edr"

    async def landing_page(self) -> JsonObject:
        return await self._json("GET", self.root)

    async def conformance(self) -> JsonObject:
        return await self._json("GET", f"{self.root}/conformance")

    async def collections(self) -> JsonObject:
        return await self._json("GET", f"{self.root}/collections")

    async def collection(self, collection_id: str) -> JsonObject:
        return await self._json("GET", f"{self.root}/collections/{encode_path_segment(collection_id)}")

    async def position(
        self,
        collection_id: str,
        coords: str | Sequence[float],
        **options: Any,
    ) -> JsonObject | None:
        """Async counterpart to :meth:`EdrClient.position`."""
        path = f"{self.root}/collections/{encode_path_segment(collection_id)}/position"
        response = await self.client._request("GET", path, params=_position_params(coords, options))
        return _parse_coverage_response(response)

    async def cube(
        self,
        collection_id: str,
        bbox: str | Sequence[float],
        **options: Any,
    ) -> JsonObject | None:
        """Async counterpart to :meth:`EdrClient.cube`."""
        path = f"{self.root}/collections/{encode_path_segment(collection_id)}/cube"
        response = await self.client._request("GET", path, params=_cube_params(bbox, options))
        return _parse_coverage_response(response)


__all__ = [
    "AsyncEdrClient",
    "EdrClient",
    "Params",
    "coverage_to_rows",
    "coverage_to_xarray",
]
