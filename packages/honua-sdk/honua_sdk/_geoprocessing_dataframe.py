"""Send a GeoDataFrame to a vector process and read its results back into one."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from ._feature_crs import WGS84_SRID, is_unlabelled, with_srid
from ._geoprocessing_lifecycle import SubmissionOptions
from ._geoprocessing_models import CrsReference, JsonObject, LayerReference
from ._geoprocessing_requests import _layer_inputs, geometry_output_srid, takes_one_geometry
from ._geoprocessing_results import _feature_collection_from_output, _missing_feature_collection_error

if TYPE_CHECKING:  # pragma: no cover - typing only
    import geopandas as gpd


_TARGET_CRS_PARAMETERS = ("toSrid", "targetSrid")


class DataframeRequest:
    """The process executions that compute one GeoDataFrame from another."""

    def __init__(self, process_id: str, gdf: gpd.GeoDataFrame, parameters: Mapping[str, Any] | None) -> None:
        from .geopandas import features_in_frame_crs

        self._process_id = process_id
        self._parameters = parameters
        self._is_per_row = takes_one_geometry(process_id)
        srid = gdf.crs.to_epsg() if gdf.crs is not None else WGS84_SRID
        self._source_crs = gdf.crs
        self._frame = gdf if srid is not None else gdf.to_crs(epsg=WGS84_SRID)
        self._srid = srid or WGS84_SRID
        self._features = features_in_frame_crs(self._frame)["features"]
        self.submission = SubmissionOptions(respond_async=not self._is_per_row)
        batches = [[item] for item in self._features if item["geometry"]] if self._is_per_row else [self._features]
        self.inputs = tuple(self._inputs_of(batch) for batch in batches)

    def _inputs_of(self, features: Sequence[Mapping[str, Any]]) -> JsonObject:
        collection = {"type": "FeatureCollection", "features": features}
        layer = LayerReference.from_geojson(collection, crs=CrsReference.from_epsg(self._srid))
        return _layer_inputs(self._process_id, layer, self._parameters)

    def frame_from(self, results: Sequence[JsonObject]) -> gpd.GeoDataFrame:
        """Build the resulting frame from the results of every execution, in order."""
        frames = [self._result_frame(inputs, result) for inputs, result in zip(self.inputs, results, strict=True)]
        frame = self._rows_with_new_geometries(frames) if self._is_per_row else frames[0]
        if self._source_crs is None or frame.crs is None or self._asks_for_another_crs():
            return frame
        return frame.to_crs(self._source_crs)

    def _asks_for_another_crs(self) -> bool:
        return any((self._parameters or {}).get(name) is not None for name in _TARGET_CRS_PARAMETERS)

    def _result_frame(self, inputs: JsonObject, result: JsonObject) -> gpd.GeoDataFrame:
        from .geopandas import ogc_features_to_geodataframe

        collection = _feature_collection_from_output(result)
        if collection is None:
            raise _missing_feature_collection_error(result)
        is_geometry_process = self._process_id.startswith("geometry.")
        if is_geometry_process and is_unlabelled(collection):
            collection = dict(with_srid(collection, geometry_output_srid(inputs)))
        return ogc_features_to_geodataframe(collection)

    def _rows_with_new_geometries(self, frames: Sequence[gpd.GeoDataFrame]) -> gpd.GeoDataFrame:
        """Put the geometry that each execution returned into its row, and keep the rows that have none."""
        import geopandas

        answers = iter(frames)
        geometries = [next(answers).geometry.iloc[0] if item["geometry"] else None for item in self._features]
        crs = frames[0].crs if frames else self._frame.crs
        column = geopandas.GeoSeries(geometries, index=self._frame.index, crs=crs)
        return self._frame.set_geometry(column.rename(self._frame.geometry.name))
