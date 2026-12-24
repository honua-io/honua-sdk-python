"""Typed fluent mixins for top-12 vector, raster, and surface GP wrappers."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Self

from ._geoprocessing_inputs import JsonObject, LayerInput, OverlayInput
from ._geoprocessing_lifecycle import ExecutionOptions
from ._geoprocessing_models import LayerReference
from ._geoprocessing_raster_analytics import (
    CONTOUR_PROCESS_ID,
    MAP_ALGEBRA_PROCESS_ID,
    SLOPE_PROCESS_ID,
    SPECTRAL_INDEX_PROCESS_ID,
    VIEWSHED_PROCESS_ID,
    ZONAL_STATISTICS_PROCESS_ID,
    ContourOptions,
    MapAlgebraOptions,
    RasterBandInput,
    RasterInput,
    SlopeOptions,
    SpectralIndexOptions,
    SpectralIndexPreset,
    ViewshedOptions,
    ZonalStatisticsOptions,
    ZonesInput,
    build_contour_inputs,
    build_map_algebra_inputs,
    build_slope_inputs,
    build_spectral_index_inputs,
    build_viewshed_inputs,
    build_zonal_statistics_inputs,
)
from ._geoprocessing_requests import labelled_results
from ._geoprocessing_vector_analytics import (
    CLUSTER_PROCESS_ID,
    DENSITY_PROCESS_ID,
    HOTSPOT_PROCESS_ID,
    MANAGED_SPATIAL_JOIN_PROCESS_ID,
    NEAR_PROCESS_ID,
    SUMMARIZE_PROCESS_ID,
    ClusterOptions,
    DensityOptions,
    HotspotOptions,
    NearOptions,
    SpatialJoinOptions,
    SummarizeOptions,
    build_cluster_inputs,
    build_density_inputs,
    build_hotspot_inputs,
    build_near_inputs,
    build_summarize_inputs,
    cluster_params,
    density_params,
    hotspot_params,
    near_params,
    resolve_spatial_join_call,
    resolve_spatial_join_for_layer,
    summarize_params,
)
from ._masked_printing import print_without_credentials

if TYPE_CHECKING:  # pragma: no cover - typing only
    from ._geoprocessing_chain import _AsyncGpRunner, _SyncGpRunner
    from ._geoprocessing_chain_run import PlannedStep


@print_without_credentials
@dataclass(frozen=True)
class _FluentCall:
    process_id: str
    inputs: Mapping[str, Any]
    execution: ExecutionOptions | None = None


def _run_fluent_sync(gp: _SyncGpRunner, call: _FluentCall) -> JsonObject:
    opts = call.execution or ExecutionOptions()
    results = gp._finish(gp.submit_request(call.process_id, call.inputs, opts.submission), opts)
    return labelled_results(call.process_id, call.inputs, results)


async def _run_fluent_async(gp: _AsyncGpRunner, call: _FluentCall) -> JsonObject:
    opts = call.execution or ExecutionOptions()
    results = await gp._finish(await gp.submit_request(call.process_id, call.inputs, opts.submission), opts)
    return labelled_results(call.process_id, call.inputs, results)


_MANAGED_ANALYTICS_STEP_KINDS = frozenset({"summarize", "near", "cluster", "density", "hotspot"})


def resolve_analytics_chain_step(layer: LayerReference, step: PlannedStep) -> tuple[str, JsonObject] | None:
    """Resolve analytics chain steps, returning ``None`` for non-analytics step kinds."""
    if step.kind == "spatial_join":
        join_layer = step.params["__join_layer__"]
        options = step.params.get("__options__")
        return resolve_spatial_join_for_layer(layer, join_layer, options)
    if step.kind in _MANAGED_ANALYTICS_STEP_KINDS:
        inputs = layer.to_managed_inputs(process_id=step.process_id)
        inputs.update(step.params)
        return step.process_id, inputs
    return None


class _AnalyticsChainMixin:
    """Vector analytics chain step methods shared by sync and async GP chains."""

    def _append_analytics(self, kind: str, call: _FluentCall) -> Self:
        raise NotImplementedError  # pragma: no cover

    def spatial_join(
        self,
        join_layer: LayerInput | OverlayInput,
        options: SpatialJoinOptions | None = None,
    ) -> Self:
        """Append a spatial join step (dispatched to catalog or managed process)."""
        opts = options or SpatialJoinOptions()
        params = {"__join_layer__": join_layer, "__options__": opts}
        return self._append_analytics(
            "spatial_join", _FluentCall(MANAGED_SPATIAL_JOIN_PROCESS_ID, params, opts.execution)
        )

    def summarize(self, options: SummarizeOptions | None = None) -> Self:
        """Append a summary statistics step (``statistics.summarize``)."""
        opts = options or SummarizeOptions()
        return self._append_analytics(
            "summarize", _FluentCall(SUMMARIZE_PROCESS_ID, summarize_params(opts), opts.execution)
        )

    def near(
        self,
        near_layer: OverlayInput,
        options: NearOptions | None = None,
    ) -> Self:
        """Append a nearest-feature proximity step (``proximity.near``)."""
        opts = options or NearOptions()
        return self._append_analytics(
            "near", _FluentCall(NEAR_PROCESS_ID, near_params(near_layer, opts), opts.execution)
        )

    def cluster(self, options: ClusterOptions) -> Self:
        """Append a spatial clustering step (``analytics.cluster-managed``)."""
        return self._append_analytics(
            "cluster", _FluentCall(CLUSTER_PROCESS_ID, cluster_params(options), options.execution)
        )

    def density(self, options: DensityOptions) -> Self:
        """Append a density binning step (``analytics.density-managed``)."""
        return self._append_analytics(
            "density", _FluentCall(DENSITY_PROCESS_ID, density_params(options), options.execution)
        )

    def hotspot(self, options: HotspotOptions) -> Self:
        """Append a Getis-Ord Gi* hot spot step (``analytics.hotspot-managed``)."""
        return self._append_analytics(
            "hotspot", _FluentCall(HOTSPOT_PROCESS_ID, hotspot_params(options), options.execution)
        )


class _SyncAnalyticsGeoprocessingMixin:
    """Top-12 typed synchronous analytics, raster, and surface GP wrappers."""

    def spatial_join(
        self: _SyncGpRunner,
        input_layer: LayerInput,
        join_layer: LayerInput | OverlayInput,
        options: SpatialJoinOptions | None = None,
    ) -> JsonObject:
        """Join attributes or aggregates from *join_layer* onto *input_layer*."""
        opts = options or SpatialJoinOptions()
        process_id, inputs = resolve_spatial_join_call(input_layer, join_layer, opts)
        return _run_fluent_sync(self, _FluentCall(process_id, inputs, opts.execution))

    def summarize(
        self: _SyncGpRunner,
        input_layer: LayerInput,
        options: SummarizeOptions | None = None,
    ) -> JsonObject:
        """Compute grouped summary statistics via ``statistics.summarize``."""
        opts = options or SummarizeOptions()
        inputs = build_summarize_inputs(input_layer, opts)
        return _run_fluent_sync(self, _FluentCall(SUMMARIZE_PROCESS_ID, inputs, opts.execution))

    def near(
        self: _SyncGpRunner,
        input_layer: LayerInput,
        near_layer: OverlayInput,
        options: NearOptions | None = None,
    ) -> JsonObject:
        """Annotate each feature in *input_layer* with its nearest feature in *near_layer*."""
        opts = options or NearOptions()
        inputs = build_near_inputs(input_layer, near_layer, opts)
        return _run_fluent_sync(self, _FluentCall(NEAR_PROCESS_ID, inputs, opts.execution))

    def cluster(self: _SyncGpRunner, input_layer: LayerInput, options: ClusterOptions) -> JsonObject:
        """Cluster features using DBSCAN or K-Means via ``analytics.cluster-managed``."""
        inputs = build_cluster_inputs(input_layer, options)
        return _run_fluent_sync(self, _FluentCall(CLUSTER_PROCESS_ID, inputs, options.execution))

    def density(self: _SyncGpRunner, input_layer: LayerInput, options: DensityOptions) -> JsonObject:
        """Bin features into hex or square density cells via ``analytics.density-managed``."""
        inputs = build_density_inputs(input_layer, options)
        return _run_fluent_sync(self, _FluentCall(DENSITY_PROCESS_ID, inputs, options.execution))

    def hotspot(self: _SyncGpRunner, input_layer: LayerInput, options: HotspotOptions) -> JsonObject:
        """Compute Getis-Ord Gi* hot spot scores via ``analytics.hotspot-managed``."""
        inputs = build_hotspot_inputs(input_layer, options)
        return _run_fluent_sync(self, _FluentCall(HOTSPOT_PROCESS_ID, inputs, options.execution))

    def zonal_statistics(
        self: _SyncGpRunner,
        raster: RasterInput,
        zones: ZonesInput,
        options: ZonalStatisticsOptions | None = None,
    ) -> JsonObject:
        """Aggregate raster cell values over polygon *zones* via ``raster.zonal-statistics``."""
        opts = options or ZonalStatisticsOptions()
        inputs = build_zonal_statistics_inputs(raster, zones, opts)
        return _run_fluent_sync(self, _FluentCall(ZONAL_STATISTICS_PROCESS_ID, inputs, opts.execution))

    def map_algebra(
        self: _SyncGpRunner,
        sources: Sequence[RasterBandInput],
        expression: str,
        options: MapAlgebraOptions | None = None,
    ) -> JsonObject:
        """Evaluate a map-algebra *expression* over band rasters A..Z via ``raster.map-algebra``."""
        opts = options or MapAlgebraOptions()
        inputs = build_map_algebra_inputs(sources, expression, opts)
        return _run_fluent_sync(self, _FluentCall(MAP_ALGEBRA_PROCESS_ID, inputs, opts.execution))

    def spectral_index(
        self: _SyncGpRunner,
        index: SpectralIndexPreset,
        options: SpectralIndexOptions,
    ) -> JsonObject:
        """Compute a spectral index (NDVI, NDWI, NDBI, SAVI, EVI) via ``raster.spectral-index``."""
        inputs = build_spectral_index_inputs(index, options)
        return _run_fluent_sync(self, _FluentCall(SPECTRAL_INDEX_PROCESS_ID, inputs, options.execution))

    def viewshed(self: _SyncGpRunner, raster: RasterInput, options: ViewshedOptions) -> JsonObject:
        """Compute line-of-sight visibility over a DEM via ``surface.viewshed``."""
        inputs = build_viewshed_inputs(raster, options)
        return _run_fluent_sync(self, _FluentCall(VIEWSHED_PROCESS_ID, inputs, options.execution))

    def slope(
        self: _SyncGpRunner,
        raster: RasterInput,
        options: SlopeOptions | None = None,
    ) -> JsonObject:
        """Compute terrain slope in degrees or percent via ``surface.slope``."""
        opts = options or SlopeOptions()
        inputs = build_slope_inputs(raster, opts)
        return _run_fluent_sync(self, _FluentCall(SLOPE_PROCESS_ID, inputs, opts.execution))

    def contour(self: _SyncGpRunner, raster: RasterInput, options: ContourOptions) -> JsonObject:
        """Extract elevation contour isolines via ``surface.contour``."""
        inputs = build_contour_inputs(raster, options)
        return _run_fluent_sync(self, _FluentCall(CONTOUR_PROCESS_ID, inputs, options.execution))


class _AsyncAnalyticsGeoprocessingMixin:
    """Top-12 typed asynchronous analytics, raster, and surface GP wrappers."""

    async def spatial_join(
        self: _AsyncGpRunner,
        input_layer: LayerInput,
        join_layer: LayerInput | OverlayInput,
        options: SpatialJoinOptions | None = None,
    ) -> JsonObject:
        """Join attributes or aggregates from *join_layer* onto *input_layer*."""
        opts = options or SpatialJoinOptions()
        process_id, inputs = resolve_spatial_join_call(input_layer, join_layer, opts)
        return await _run_fluent_async(self, _FluentCall(process_id, inputs, opts.execution))

    async def summarize(
        self: _AsyncGpRunner,
        input_layer: LayerInput,
        options: SummarizeOptions | None = None,
    ) -> JsonObject:
        """Compute grouped summary statistics via ``statistics.summarize``."""
        opts = options or SummarizeOptions()
        inputs = build_summarize_inputs(input_layer, opts)
        return await _run_fluent_async(self, _FluentCall(SUMMARIZE_PROCESS_ID, inputs, opts.execution))

    async def near(
        self: _AsyncGpRunner,
        input_layer: LayerInput,
        near_layer: OverlayInput,
        options: NearOptions | None = None,
    ) -> JsonObject:
        """Annotate each feature in *input_layer* with its nearest feature in *near_layer*."""
        opts = options or NearOptions()
        inputs = build_near_inputs(input_layer, near_layer, opts)
        return await _run_fluent_async(self, _FluentCall(NEAR_PROCESS_ID, inputs, opts.execution))

    async def cluster(self: _AsyncGpRunner, input_layer: LayerInput, options: ClusterOptions) -> JsonObject:
        """Cluster features using DBSCAN or K-Means via ``analytics.cluster-managed``."""
        inputs = build_cluster_inputs(input_layer, options)
        return await _run_fluent_async(self, _FluentCall(CLUSTER_PROCESS_ID, inputs, options.execution))

    async def density(self: _AsyncGpRunner, input_layer: LayerInput, options: DensityOptions) -> JsonObject:
        """Bin features into hex or square density cells via ``analytics.density-managed``."""
        inputs = build_density_inputs(input_layer, options)
        return await _run_fluent_async(self, _FluentCall(DENSITY_PROCESS_ID, inputs, options.execution))

    async def hotspot(self: _AsyncGpRunner, input_layer: LayerInput, options: HotspotOptions) -> JsonObject:
        """Compute Getis-Ord Gi* hot spot scores via ``analytics.hotspot-managed``."""
        inputs = build_hotspot_inputs(input_layer, options)
        return await _run_fluent_async(self, _FluentCall(HOTSPOT_PROCESS_ID, inputs, options.execution))

    async def zonal_statistics(
        self: _AsyncGpRunner,
        raster: RasterInput,
        zones: ZonesInput,
        options: ZonalStatisticsOptions | None = None,
    ) -> JsonObject:
        """Aggregate raster cell values over polygon *zones* via ``raster.zonal-statistics``."""
        opts = options or ZonalStatisticsOptions()
        inputs = build_zonal_statistics_inputs(raster, zones, opts)
        return await _run_fluent_async(self, _FluentCall(ZONAL_STATISTICS_PROCESS_ID, inputs, opts.execution))

    async def map_algebra(
        self: _AsyncGpRunner,
        sources: Sequence[RasterBandInput],
        expression: str,
        options: MapAlgebraOptions | None = None,
    ) -> JsonObject:
        """Evaluate a map-algebra *expression* over band rasters A..Z via ``raster.map-algebra``."""
        opts = options or MapAlgebraOptions()
        inputs = build_map_algebra_inputs(sources, expression, opts)
        return await _run_fluent_async(self, _FluentCall(MAP_ALGEBRA_PROCESS_ID, inputs, opts.execution))

    async def spectral_index(
        self: _AsyncGpRunner,
        index: SpectralIndexPreset,
        options: SpectralIndexOptions,
    ) -> JsonObject:
        """Compute a spectral index (NDVI, NDWI, NDBI, SAVI, EVI) via ``raster.spectral-index``."""
        inputs = build_spectral_index_inputs(index, options)
        return await _run_fluent_async(self, _FluentCall(SPECTRAL_INDEX_PROCESS_ID, inputs, options.execution))

    async def viewshed(self: _AsyncGpRunner, raster: RasterInput, options: ViewshedOptions) -> JsonObject:
        """Compute line-of-sight visibility over a DEM via ``surface.viewshed``."""
        inputs = build_viewshed_inputs(raster, options)
        return await _run_fluent_async(self, _FluentCall(VIEWSHED_PROCESS_ID, inputs, options.execution))

    async def slope(
        self: _AsyncGpRunner,
        raster: RasterInput,
        options: SlopeOptions | None = None,
    ) -> JsonObject:
        """Compute terrain slope in degrees or percent via ``surface.slope``."""
        opts = options or SlopeOptions()
        inputs = build_slope_inputs(raster, opts)
        return await _run_fluent_async(self, _FluentCall(SLOPE_PROCESS_ID, inputs, opts.execution))

    async def contour(self: _AsyncGpRunner, raster: RasterInput, options: ContourOptions) -> JsonObject:
        """Extract elevation contour isolines via ``surface.contour``."""
        inputs = build_contour_inputs(raster, options)
        return await _run_fluent_async(self, _FluentCall(CONTOUR_PROCESS_ID, inputs, options.execution))
