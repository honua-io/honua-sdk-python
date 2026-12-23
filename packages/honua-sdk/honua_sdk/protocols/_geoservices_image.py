"""Internal ImageServer parameter builders for GeoServices REST clients."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Required, TypedDict, Unpack

from honua_sdk._bbox import format_bbox

from ._base import BboxValue, CsvValue, Params, _csv, _params, _query_value


class ExportImageOptions(TypedDict, total=False):
    size: tuple[int, int] | None
    image_format: str
    bbox_sr: int | str | None
    image_sr: int | str | None
    pixel_type: str | None
    no_data: str | int | float | None
    interpolation: str | None
    band_ids: CsvValue | None
    response_format: str
    extra_params: Params


class HistogramOptions(TypedDict, total=False):
    geometry_type: str
    mosaic_rule: Mapping[str, Any] | str | None
    rendering_rule: Mapping[str, Any] | str | None
    raster_ids: CsvValue | None
    band_ids: CsvValue | None
    histogram_parameters: Mapping[str, Any] | str | None
    time: str | None
    response_format: str
    extra_params: Params


class GetSamplesOptions(TypedDict, total=False):
    sample_count: int | None
    mosaic_rule: Mapping[str, Any] | str | None
    sr: int | str | None
    time: str | None
    multidimensional_definition: Sequence[Mapping[str, Any]] | Mapping[str, Any] | str | None
    response_format: str
    extra_params: Params


class MeasureOptions(TypedDict, total=False):
    geometry_type: str
    to_geometry: Mapping[str, Any] | str | None
    linear_unit: str | None
    angular_unit: str | None
    area_unit: str | None
    response_format: str
    extra_params: Params


class FindOptions(TypedDict, total=False):
    from_geometry: Mapping[str, Any] | str | None
    in_sr: int | str | None
    where: str | None
    object_ids: CsvValue | None
    max_count: int | None
    response_format: str
    extra_params: Params


class ImageProjectOptions(TypedDict, total=False):
    in_sr: Required[int | str]
    out_sr: Required[int | str]
    datum_transformation: int | str | None
    response_format: str
    extra_params: Params


def export_image_params(bbox: BboxValue, **options: Unpack[ExportImageOptions]) -> dict[str, Any]:
    params = _params(
        {
            "f": options.get("response_format", "image"),
            "bbox": format_bbox(bbox),
            "format": options.get("image_format", "png"),
        },
        None,
    )
    size = options.get("size")
    if size is not None:
        params["size"] = f"{size[0]},{size[1]}"
    for opt_key, wire_key in (
        ("bbox_sr", "bboxSR"),
        ("image_sr", "imageSR"),
        ("pixel_type", "pixelType"),
        ("no_data", "noData"),
        ("interpolation", "interpolation"),
    ):
        val = options.get(opt_key)
        if val is not None:
            params[wire_key] = val
    band_ids = options.get("band_ids")
    if band_ids is not None:
        params["bandIds"] = _csv(band_ids)
    extra_params = options.get("extra_params")
    if extra_params:
        params.update(extra_params)
    return params


def histogram_params(
    geometry: Mapping[str, Any] | str, **options: Unpack[HistogramOptions]
) -> dict[str, Any]:
    """Shared param builder for ``computeHistograms`` and ``computeStatisticsHistograms``."""
    params = _params(
        {
            "f": options.get("response_format", "json"),
            "geometry": _query_value(geometry),
            "geometryType": options.get("geometry_type", "esriGeometryEnvelope"),
        },
        None,
    )
    for opt_key, wire_key in (
        ("mosaic_rule", "mosaicRule"),
        ("rendering_rule", "renderingRule"),
        ("histogram_parameters", "histogramParameters"),
    ):
        val = options.get(opt_key)
        if val is not None:
            params[wire_key] = _query_value(val)
    raster_ids = options.get("raster_ids")
    if raster_ids is not None:
        params["rasterIds"] = _csv(raster_ids)
    band_ids = options.get("band_ids")
    if band_ids is not None:
        params["bandIds"] = _csv(band_ids)
    time = options.get("time")
    if time is not None:
        params["time"] = time
    extra_params = options.get("extra_params")
    if extra_params:
        params.update(extra_params)
    return params


def get_samples_params(
    geometry: Mapping[str, Any] | str, **options: Unpack[GetSamplesOptions]
) -> dict[str, Any]:
    params = _params({"f": options.get("response_format", "json"), "geometry": _query_value(geometry)}, None)
    if (sample_count := options.get("sample_count")) is not None:
        params["sampleCount"] = sample_count
    if (mosaic_rule := options.get("mosaic_rule")) is not None:
        params["mosaicRule"] = _query_value(mosaic_rule)
    if (sr := options.get("sr")) is not None:
        params["sr"] = sr
    if (time := options.get("time")) is not None:
        params["time"] = time
    if (md_def := options.get("multidimensional_definition")) is not None:
        params["multidimensionalDefinition"] = _query_value(md_def)
    if extra_params := options.get("extra_params"):
        params.update(extra_params)
    return params


def measure_params(
    from_geometry: Mapping[str, Any] | str,
    measure_operation: str,
    **options: Unpack[MeasureOptions],
) -> dict[str, Any]:
    params = _params(
        {
            "f": options.get("response_format", "json"),
            "fromGeometry": _query_value(from_geometry),
            "geometryType": options.get("geometry_type", "esriGeometryPoint"),
            "measureOperation": measure_operation,
        },
        None,
    )
    if (to_geometry := options.get("to_geometry")) is not None:
        params["toGeometry"] = _query_value(to_geometry)
    for opt_key, wire_key in (
        ("linear_unit", "linearUnit"),
        ("angular_unit", "angularUnit"),
        ("area_unit", "areaUnit"),
    ):
        val = options.get(opt_key)
        if val is not None:
            params[wire_key] = val
    if extra_params := options.get("extra_params"):
        params.update(extra_params)
    return params


def find_params(to_geometry: Mapping[str, Any] | str, **options: Unpack[FindOptions]) -> dict[str, Any]:
    params = _params({"f": options.get("response_format", "json"), "toGeometry": _query_value(to_geometry)}, None)
    if (from_geometry := options.get("from_geometry")) is not None:
        params["fromGeometry"] = _query_value(from_geometry)
    if (in_sr := options.get("in_sr")) is not None:
        params["inSR"] = in_sr
    if (where := options.get("where")) is not None:
        params["where"] = where
    if (object_ids := options.get("object_ids")) is not None:
        params["objectIds"] = _csv(object_ids)
    if (max_count := options.get("max_count")) is not None:
        params["maxCount"] = max_count
    if extra_params := options.get("extra_params"):
        params.update(extra_params)
    return params


def image_project_params(geometries: Any, **options: Unpack[ImageProjectOptions]) -> dict[str, Any]:
    params = _params(
        {
            "f": options.get("response_format", "json"),
            "geometries": _query_value(geometries),
            "inSR": options["in_sr"],
            "outSR": options["out_sr"],
        },
        None,
    )
    if (datum := options.get("datum_transformation")) is not None:
        params["datumTransformation"] = datum
    if extra_params := options.get("extra_params"):
        params.update(extra_params)
    return params
