"""Keep the coordinate system of features next to their coordinates while a local file is read or written."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from honua_sdk._feature_reference import UNKNOWN_REFERENCE, CoordinateSystem, coordinate_system, stated_axis_uri
from honua_sdk._result_crs import _crs_from_spatial_reference, reference_from_crs
from honua_sdk.models import FeatureSet, QueryFeature, Result

from ._wkt import normalize_input_features


@dataclass(frozen=True, slots=True)
class XYFeatures:
    """Features with GeoJSON geometries in x, y order. ``crs`` is ``None`` when their system is unknown."""

    features: list[QueryFeature]
    crs: str | None


def file_reference(crs: Any) -> Mapping[str, Any]:
    """Return the reference of the x, y coordinates of a file that states *crs*, or the unknown one."""
    return reference_from_crs(crs) or UNKNOWN_REFERENCE


def with_reference(features: Iterable[QueryFeature], reference: Mapping[str, Any]) -> tuple[QueryFeature, ...]:
    return tuple(replace(feature, spatial_reference=reference) for feature in features)


def xy_features(
    features: Result[Any] | FeatureSet | Sequence[Any] | Mapping[str, Any], *, crs: str | None = None
) -> XYFeatures:
    """Return *features* in the form that files hold. *crs* replaces the system that they state."""
    normalized = normalize_input_features(features)
    if crs is None:
        system = coordinate_system(features)
    else:
        system = CoordinateSystem(_crs_from_spatial_reference(reference_from_crs(crs)), stated_axis_uri(features))
    return XYFeatures([_with_x_first(feature, system) for feature in normalized], system.crs)


def _with_x_first(feature: QueryFeature, system: CoordinateSystem) -> QueryFeature:
    geometry = system.x_first(feature, feature.geometry) if feature.geometry else feature.geometry
    return feature if geometry is feature.geometry else replace(feature, geometry=geometry)


__all__ = ["XYFeatures", "file_reference", "with_reference", "xy_features"]
