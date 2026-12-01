"""Typed option dataclasses and wire-input builders for fluent raster/surface GP tools."""

from __future__ import annotations

import base64
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from ._geoprocessing_inputs import JsonObject, format_number
from ._geoprocessing_lifecycle import ExecutionOptions
from ._geoprocessing_models import LayerReference
from ._geoprocessing_results import RasterReference

ZONAL_STATISTICS_PROCESS_ID = "raster.zonal-statistics"
MAP_ALGEBRA_PROCESS_ID = "raster.map-algebra"
SPECTRAL_INDEX_PROCESS_ID = "raster.spectral-index"
VIEWSHED_PROCESS_ID = "surface.viewshed"
SLOPE_PROCESS_ID = "surface.slope"
CONTOUR_PROCESS_ID = "surface.contour"

ZonalStatisticName = Literal["count", "sum", "mean", "min", "max", "stddev", "variance"]
RasterCalcDataType = Literal["Byte", "Int16", "UInt16", "Int32", "UInt32", "Float32", "Float64"]
SpectralIndexPreset = Literal["NDVI", "NDWI", "NDBI", "SAVI", "EVI"]
SlopeUnits = Literal["degrees", "percent"]

RasterInput = RasterReference | bytes | bytearray
RasterBandInput = RasterReference | bytes | bytearray | str
ZonesInput = LayerReference | Mapping[str, Any]

_ZONAL_STATS = frozenset({"count", "sum", "mean", "min", "max", "stddev", "variance"})
_CALC_DATA_TYPES = frozenset({"Byte", "Int16", "UInt16", "Int32", "UInt32", "Float32", "Float64"})
_SLOPE_UNITS = frozenset({"degrees", "percent"})
_MAX_MAP_ALGEBRA_SOURCES = 26

_SPECTRAL_REQUIRED_BANDS: dict[str, tuple[str, ...]] = {
    "NDVI": ("nir", "red"),
    "NDWI": ("green", "nir"),
    "NDBI": ("swir", "nir"),
    "SAVI": ("nir", "red"),
    "EVI": ("nir", "red", "blue"),
}


def _require_positive(value: float, label: str) -> str:
    formatted = format_number(value, label)
    if value <= 0:
        raise ValueError(f"{label} must be > 0; got {value!r}.")
    return formatted


def _require_non_negative(value: float, label: str) -> str:
    formatted = format_number(value, label)
    if value < 0:
        raise ValueError(f"{label} must be >= 0; got {value!r}.")
    return formatted


def coerce_raster_input(raster: RasterInput) -> RasterReference:
    """Coerce a :class:`RasterReference` or raw GeoTIFF bytes to :class:`RasterReference`."""
    if isinstance(raster, RasterReference):
        return raster
    if isinstance(raster, (bytes, bytearray)):
        return RasterReference.from_geotiff_bytes(bytes(raster))
    raise TypeError("raster must be a RasterReference or raw GeoTIFF bytes.")


def coerce_raster_band_base64(band: RasterBandInput, label: str) -> str:
    """Coerce inline GeoTIFF bytes, base64 text, or a source :class:`RasterReference` to base64."""
    if isinstance(band, (bytes, bytearray)):
        if not band:
            raise ValueError(f"{label} GeoTIFF bytes must not be empty.")
        return base64.b64encode(bytes(band)).decode("ascii")
    if isinstance(band, str):
        cleaned = band.strip()
        if not cleaned:
            raise ValueError(f"{label} base64 string must not be blank.")
        return cleaned
    if isinstance(band, RasterReference):
        if band.kind != "source" or not band.source_base64:
            raise ValueError(f"{label} requires inline GeoTIFF bytes or RasterReference.from_geotiff_bytes(...).")
        return band.source_base64
    raise TypeError(f"{label} must be GeoTIFF bytes, base64 str, or RasterReference.from_geotiff_bytes(...).")


def _encode_zones_base64(zones: ZonesInput) -> str:
    if isinstance(zones, LayerReference):
        if zones.kind != "inlineGeoJson" or zones.inline_geojson is None:
            raise ValueError(
                "zones must be an inline GeoJSON FeatureCollection or LayerReference.from_geojson(...)."
            )
        fc: Mapping[str, Any] = zones.inline_geojson
    elif isinstance(zones, Mapping) and zones.get("type") == "FeatureCollection":
        fc = zones
    else:
        raise TypeError("zones must be a GeoJSON FeatureCollection mapping or inline-GeoJSON LayerReference.")
    raw = json.dumps(fc, separators=(",", ":")).encode("utf-8")
    return base64.b64encode(raw).decode("ascii")


def _format_zonal_stats(statistics: Sequence[ZonalStatisticName] | str | None) -> str | None:
    if statistics is None:
        return None
    items = (
        [part.strip().lower() for part in statistics.split(",") if part.strip()]
        if isinstance(statistics, str)
        else [str(item).strip().lower() for item in statistics if str(item).strip()]
    )
    if not items:
        return None
    for name in items:
        if name not in _ZONAL_STATS:
            raise ValueError(f"Unsupported zonal statistic {name!r}; allowed: {sorted(_ZONAL_STATS)!r}.")
    return ",".join(items)


@dataclass(frozen=True)
class ZonalStatisticsOptions:
    """Typed options for ``raster.zonal-statistics``."""

    band: int = 1
    statistics: Sequence[ZonalStatisticName] | str | None = None
    execution: ExecutionOptions | None = None

    def __post_init__(self) -> None:
        if isinstance(self.band, bool) or not isinstance(self.band, int) or self.band < 1:
            raise ValueError(f"band must be an integer >= 1; got {self.band!r}.")
        _format_zonal_stats(self.statistics)


@dataclass(frozen=True)
class MapAlgebraOptions:
    """Typed options for ``raster.map-algebra``."""

    data_type: RasterCalcDataType | None = None
    no_data: float | None = None
    execution: ExecutionOptions | None = None

    def __post_init__(self) -> None:
        if self.data_type is not None and self.data_type not in _CALC_DATA_TYPES:
            raise ValueError(f"data_type must be one of {sorted(_CALC_DATA_TYPES)!r}; got {self.data_type!r}.")
        if self.no_data is not None:
            format_number(self.no_data, "no_data")


@dataclass(frozen=True)
class SpectralIndexOptions:
    """Band rasters and optional parameters for ``raster.spectral-index``."""

    red: RasterBandInput | None = None
    nir: RasterBandInput | None = None
    green: RasterBandInput | None = None
    swir: RasterBandInput | None = None
    blue: RasterBandInput | None = None
    soil_factor: float | None = None
    no_data: float | None = None
    execution: ExecutionOptions | None = None

    def __post_init__(self) -> None:
        if self.soil_factor is not None:
            format_number(self.soil_factor, "soil_factor")
            if self.soil_factor < 0.0 or self.soil_factor > 1.0:
                raise ValueError(f"soil_factor (L) must be in [0, 1]; got {self.soil_factor!r}.")
        if self.no_data is not None:
            format_number(self.no_data, "no_data")


@dataclass(frozen=True)
class ViewshedOptions:
    """Observer coordinates and visibility parameters for ``surface.viewshed``."""

    observer_x: float
    observer_y: float
    observer_height: float = 2.0
    target_height: float = 0.0
    max_distance: float | None = None
    execution: ExecutionOptions | None = None

    def __post_init__(self) -> None:
        format_number(self.observer_x, "observer_x")
        format_number(self.observer_y, "observer_y")
        _require_non_negative(self.observer_height, "observer_height")
        _require_non_negative(self.target_height, "target_height")
        if self.max_distance is not None:
            _require_positive(self.max_distance, "max_distance")


@dataclass(frozen=True)
class SlopeOptions:
    """Typed options for ``surface.slope``."""

    units: SlopeUnits = "degrees"
    z_factor: float = 1.0
    execution: ExecutionOptions | None = None

    def __post_init__(self) -> None:
        if self.units not in _SLOPE_UNITS:
            raise ValueError(f"units must be one of {sorted(_SLOPE_UNITS)!r}; got {self.units!r}.")
        _require_positive(self.z_factor, "z_factor")


@dataclass(frozen=True)
class ContourOptions:
    """Typed options for ``surface.contour``."""

    interval: float
    base: float | None = None
    execution: ExecutionOptions | None = None

    def __post_init__(self) -> None:
        _require_positive(self.interval, "interval")
        if self.base is not None:
            format_number(self.base, "base")


def build_zonal_statistics_inputs(
    raster: RasterInput,
    zones: ZonesInput,
    options: ZonalStatisticsOptions | None = None,
) -> JsonObject:
    """Build wire inputs for ``raster.zonal-statistics``."""
    opts = options or ZonalStatisticsOptions()
    inputs: JsonObject = dict(coerce_raster_input(raster).to_inputs())
    inputs["zones"] = _encode_zones_base64(zones)
    inputs["band"] = str(opts.band)
    stats = _format_zonal_stats(opts.statistics)
    if stats is not None:
        inputs["statistics"] = stats
    return inputs


def build_map_algebra_inputs(
    sources: Sequence[RasterBandInput],
    expression: str,
    options: MapAlgebraOptions | None = None,
) -> JsonObject:
    """Build wire inputs for ``raster.map-algebra``."""
    if not sources:
        raise ValueError("sources must contain at least one raster (bound to A, B, ...).")
    if len(sources) > _MAX_MAP_ALGEBRA_SOURCES:
        raise ValueError(f"sources supports at most {_MAX_MAP_ALGEBRA_SOURCES} rasters (A-Z); got {len(sources)}.")
    if not expression.strip():
        raise ValueError("expression must be a non-empty map-algebra formula.")
    opts = options or MapAlgebraOptions()
    encoded = [coerce_raster_band_base64(item, f"sources[{idx}]") for idx, item in enumerate(sources)]
    inputs: JsonObject = {
        "sources": "|".join(encoded),
        "expression": expression.strip(),
    }
    if opts.data_type is not None:
        inputs["dataType"] = opts.data_type
    if opts.no_data is not None:
        inputs["noData"] = format_number(opts.no_data, "no_data")
    return inputs


def build_spectral_index_inputs(index: SpectralIndexPreset, options: SpectralIndexOptions) -> JsonObject:
    """Build wire inputs for ``raster.spectral-index``."""
    normalized = index.strip().upper()
    required = _SPECTRAL_REQUIRED_BANDS.get(normalized)
    if required is None:
        raise ValueError(f"index must be one of {sorted(_SPECTRAL_REQUIRED_BANDS)!r}; got {index!r}.")
    bands: dict[str, RasterBandInput | None] = {
        "red": options.red,
        "nir": options.nir,
        "green": options.green,
        "swir": options.swir,
        "blue": options.blue,
    }
    missing = [role for role in required if bands[role] is None]
    if missing:
        raise ValueError(f"Spectral index {normalized!r} requires band(s): {', '.join(missing)}.")
    inputs: JsonObject = {"index": normalized}
    for role, value in bands.items():
        if value is not None:
            inputs[role] = coerce_raster_band_base64(value, role)
    if options.soil_factor is not None:
        inputs["L"] = format_number(options.soil_factor, "soil_factor")
    if options.no_data is not None:
        inputs["noData"] = format_number(options.no_data, "no_data")
    return inputs


def build_viewshed_inputs(raster: RasterInput, options: ViewshedOptions) -> JsonObject:
    """Build wire inputs for ``surface.viewshed``."""
    inputs: JsonObject = dict(coerce_raster_input(raster).to_inputs())
    inputs["observerX"] = format_number(options.observer_x, "observer_x")
    inputs["observerY"] = format_number(options.observer_y, "observer_y")
    inputs["observerHeight"] = _require_non_negative(options.observer_height, "observer_height")
    inputs["targetHeight"] = _require_non_negative(options.target_height, "target_height")
    if options.max_distance is not None:
        inputs["maxDistance"] = _require_positive(options.max_distance, "max_distance")
    return inputs


def build_slope_inputs(raster: RasterInput, options: SlopeOptions | None = None) -> JsonObject:
    """Build wire inputs for ``surface.slope``."""
    opts = options or SlopeOptions()
    inputs: JsonObject = dict(coerce_raster_input(raster).to_inputs())
    inputs["units"] = opts.units
    inputs["zFactor"] = _require_positive(opts.z_factor, "z_factor")
    return inputs


def build_contour_inputs(raster: RasterInput, options: ContourOptions) -> JsonObject:
    """Build wire inputs for ``surface.contour``."""
    inputs: JsonObject = dict(coerce_raster_input(raster).to_inputs())
    inputs["interval"] = _require_positive(options.interval, "interval")
    if options.base is not None:
        inputs["base"] = format_number(options.base, "base")
    return inputs
