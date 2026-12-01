"""Internal GeometryServer parameter builders for GeoServices REST clients."""

from __future__ import annotations

from typing import Any, Required, TypedDict, Unpack

from ._base import CsvValue, Params, _csv, _query_value


class GeometryProjectOptions(TypedDict, total=False):
    in_sr: Required[int | str]
    out_sr: Required[int | str]
    extra_params: Params


class GeometryBufferOptions(TypedDict, total=False):
    in_sr: Required[int | str]
    distances: Required[CsvValue]
    unit: str | None
    extra_params: Params


def geometry_project_params(geometries: Any, **options: Unpack[GeometryProjectOptions]) -> dict[str, Any]:
    params: dict[str, Any] = {
        "geometries": _query_value(geometries),
        "inSR": options["in_sr"],
        "outSR": options["out_sr"],
    }
    if extra_params := options.get("extra_params"):
        params.update(extra_params)
    return params


def geometry_buffer_params(geometries: Any, **options: Unpack[GeometryBufferOptions]) -> dict[str, Any]:
    params: dict[str, Any] = {
        "geometries": _query_value(geometries),
        "inSR": options["in_sr"],
        "distances": _csv(options["distances"]),
    }
    if extra_params := options.get("extra_params"):
        params.update(extra_params)
    if (unit := options.get("unit")) is not None:
        params["unit"] = unit
    return params


def geometry_simplify_params(
    geometries: Any,
    *,
    sr: int | str | None = None,
    extra_params: Params = None,
) -> dict[str, Any]:
    params: dict[str, Any] = {"geometries": _query_value(geometries)}
    if extra_params:
        params.update(extra_params)
    if sr is not None:
        params["sr"] = sr
    return params
