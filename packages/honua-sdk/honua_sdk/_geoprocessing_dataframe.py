"""Send a GeoDataFrame to a vector process and read its results back into one."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from ._feature_crs import WGS84_SRID, declared_srid, is_unlabelled, with_srid
from ._geoprocessing_models import CrsReference, JsonObject, LayerReference
from ._geoprocessing_requests import (
    _layer_inputs,
    geometry_output_srid,
    requested_output_srid,
    takes_one_geometry,
)
from ._geoprocessing_results import _feature_collection_from_output, _missing_feature_collection_error

if TYPE_CHECKING:  # pragma: no cover - typing only
    import geopandas as gpd


def _frame_srid(gdf: gpd.GeoDataFrame) -> int:
    if gdf.crs is None or gdf.crs.to_authority() == ("OGC", "CRS84"):
        return WGS84_SRID
    srid = gdf.crs.to_epsg()
    if srid is None:
        raise ValueError(
            "The coordinate system of the GeoDataFrame has no EPSG code, which the server needs. "
            "Call gdf.to_crs(epsg=...) first."
        )
    return int(srid)


def _first_geometry(answer: gpd.GeoDataFrame) -> Any:
    return answer.geometry.iloc[0] if len(answer) else None


class DataframeRequest:
    """The process executions that compute one GeoDataFrame from another."""

    def __init__(self, process_id: str, gdf: gpd.GeoDataFrame, parameters: Mapping[str, Any] | None) -> None:
        from .geopandas import features_in_frame_crs

        self._process_id = process_id
        self._parameters = parameters
        self.is_per_row = takes_one_geometry(process_id)
        self._frame = gdf
        self._srid = _frame_srid(gdf)
        self._requested_srid = requested_output_srid(parameters or {})
        self._features = features_in_frame_crs(gdf)["features"]
        batches = [[item] for item in self._features if item["geometry"]] if self.is_per_row else [self._features]
        self.inputs = tuple(self._inputs_of(batch) for batch in batches)

    def _inputs_of(self, features: Sequence[Mapping[str, Any]]) -> JsonObject:
        collection = {"type": "FeatureCollection", "features": features}
        layer = LayerReference.from_geojson(collection, crs=CrsReference.from_epsg(self._srid))
        return _layer_inputs(self._process_id, layer, self._parameters)

    def frame_from(self, results: Sequence[JsonObject]) -> gpd.GeoDataFrame:
        """Build the resulting frame from the results of every execution, in order."""
        frames = [self._result_frame(inputs, result) for inputs, result in zip(self.inputs, results, strict=True)]
        frame = self._rows_with_new_geometries(frames) if self.is_per_row else frames[0]
        if self._frame.crs is None or frame.crs is None or self._requested_srid is not None:
            return frame
        return frame.to_crs(self._frame.crs)

    def _result_frame(self, inputs: JsonObject, result: JsonObject) -> gpd.GeoDataFrame:
        from .geopandas import ogc_features_to_geodataframe

        collection = _feature_collection_from_output(result)
        if collection is None:
            raise _missing_feature_collection_error(result)
        is_geometry_process = self._process_id.startswith("geometry.")
        if is_geometry_process and is_unlabelled(collection):
            collection = dict(with_srid(collection, geometry_output_srid(inputs)))
        if not collection["features"] and declared_srid(collection) is None:
            collection = dict(with_srid(collection, self._requested_srid or self._srid))
        return ogc_features_to_geodataframe(collection)

    def _rows_with_new_geometries(self, frames: Sequence[gpd.GeoDataFrame]) -> gpd.GeoDataFrame:
        """Put the geometry that each execution returned into its row, and keep the rows that have none."""
        import geopandas

        answers = iter(frames)
        geometries = [_first_geometry(next(answers)) if item["geometry"] else None for item in self._features]
        crs = frames[0].crs if frames else (self._requested_srid or self._frame.crs)
        column = geopandas.GeoSeries(geometries, index=self._frame.index, crs=crs)
        return self._frame.set_geometry(column.rename(self._frame.geometry.name))
