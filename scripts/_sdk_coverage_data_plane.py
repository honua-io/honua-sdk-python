"""Data-plane protocol and format coverage entries for ``scripts/gen_sdk_coverage.py``."""

from __future__ import annotations

import dataclasses


@dataclasses.dataclass(frozen=True)
class CoverageEntry:
    key: str
    status: str  # "covered" | "partial"
    entrypoints: tuple[str, ...]
    note: str | None = None


DATA_PLANE_COVERAGE: tuple[CoverageEntry, ...] = (
    CoverageEntry(
        key="serve.grpc",
        status="covered",
        entrypoints=(
            "honua_sdk.grpc.HonuaGrpcClient",
            "honua_sdk.grpc.HonuaGrpcAsyncClient",
            "honua_sdk.grpc.AsyncHonuaGrpcClient",
            "honua_sdk.HonuaClient.grpc",
            "honua_sdk.AsyncHonuaClient.grpc",
        ),
    ),
    CoverageEntry(
        key="serve.geoservices-root",
        status="covered",
        entrypoints=(
            "honua_sdk.AsyncHonuaClient.list_services",
            "honua_sdk.AsyncHonuaClient.list_service_summaries",
        ),
    ),
    CoverageEntry(
        key="serve.geoservices-featureserver",
        status="covered",
        entrypoints=(
            "honua_sdk.protocols.GeoServicesFeatureServerClient",
            "honua_sdk.protocols.AsyncGeoServicesFeatureServerClient",
            "honua_sdk.AsyncHonuaClient.feature_server",
        ),
    ),
    CoverageEntry(
        key="format.geoarrow",
        status="covered",
        entrypoints=(
            "honua_sdk.HonuaClient.query_arrow",
            "honua_sdk.AsyncHonuaClient.query_arrow",
            "honua_sdk.arrow.decode_arrow_ipc",
            "honua_sdk.geopandas.arrow_to_geodataframe",
        ),
    ),
    CoverageEntry(
        key="format.geoparquet",
        status="covered",
        entrypoints=(
            "honua_sdk.HonuaClient.query_parquet",
            "honua_sdk.AsyncHonuaClient.query_parquet",
            "honua_sdk.arrow.decode_parquet",
            "honua_sdk.geopandas.parquet_to_geodataframe",
        ),
    ),
    CoverageEntry(
        key="editing.branch-versioning",
        status="covered",
        entrypoints=(
            "honua_sdk.protocols.VersionManagementClient",
            "honua_sdk.protocols.AsyncVersionManagementClient",
            "honua_sdk.HonuaClient.version_management",
            "honua_sdk.AsyncHonuaClient.version_management",
        ),
    ),
    CoverageEntry(
        key="editing.featureserver-edits",
        status="covered",
        entrypoints=(
            "honua_sdk.protocols.GeoServicesFeatureServerClient.apply_edits",
            "honua_sdk.AsyncHonuaClient.apply_edits",
            "honua_sdk.AsyncHonuaClient.apply_edits_result",
        ),
    ),
    CoverageEntry(
        key="serve.geoservices-mapserver",
        status="covered",
        entrypoints=(
            "honua_sdk.protocols.GeoServicesMapServerClient",
            "honua_sdk.protocols.AsyncGeoServicesMapServerClient",
            "honua_sdk.AsyncHonuaClient.map_server",
            "honua_sdk.AsyncHonuaClient.export_map",
        ),
    ),
    CoverageEntry(
        key="serve.geoservices-imageserver",
        status="covered",
        entrypoints=(
            "honua_sdk.protocols.GeoServicesImageServerClient",
            "honua_sdk.protocols.AsyncGeoServicesImageServerClient",
            "honua_sdk.AsyncHonuaClient.image_server",
        ),
    ),
    CoverageEntry(
        key="serve.geoservices-geometry-service",
        status="covered",
        entrypoints=(
            "honua_sdk.protocols.GeoServicesGeometryServerClient",
            "honua_sdk.protocols.AsyncGeoServicesGeometryServerClient",
            "honua_sdk.AsyncHonuaClient.geometry_server",
        ),
    ),
    CoverageEntry(
        key="raster.cloud-cog-serving",
        status="covered",
        entrypoints=(
            "honua_sdk.cog.CogSession",
            "honua_sdk.cog.AsyncCogSession",
            "honua_sdk.cog.CogClient",
            "honua_sdk.cog.AsyncCogClient",
            "honua_sdk.AsyncHonuaClient.cog",
        ),
    ),
    CoverageEntry(
        key="raster.temporal-mosaic",
        status="partial",
        entrypoints=(
            "honua_sdk.protocols.GeoServicesImageServerClient.compute_histograms",
            "honua_sdk.protocols.GeoServicesImageServerClient.compute_statistics_histograms",
            "honua_sdk.protocols.GeoServicesImageServerClient.get_samples",
        ),
        note=(
            "mosaic_rule + a single ISO-8601 time instant select a raster "
            "temporal mosaic on the ImageServer histogram/statistics/sample "
            "analysis operations only. export_image, tile, identify, and "
            "query do not accept a typed time/mosaic_rule parameter (only "
            "generic extra_params passthrough), so temporal mosaic selection "
            "does not extend to raster rendering/export."
        ),
    ),
    CoverageEntry(
        key="raster.multidim-coverage",
        status="partial",
        entrypoints=(
            "honua_sdk.protocols.GeoServicesImageServerClient.multidimensional_info",
            "honua_sdk.protocols.ZarrClient",
            "honua_sdk.protocols.AsyncZarrClient",
            "honua_sdk.protocols.HonuaZarrStore",
            "honua_sdk.HonuaClient.zarr",
            "honua_sdk.AsyncHonuaClient.zarr",
        ),
        note=(
            "Covers ImageServer multidimensionalInfo queries plus data-plane "
            "Zarr datacube PNG tiles, Zarr v2/v3 array metadata and bounded "
            "chunk reads, xarray/Zarr store mapping, and client-side readiness "
            "checks (control-plane store registration lives in honua-admin). "
            "NetCDF4/HDF5 registration remains outside the client surface."
        ),
    ),
    CoverageEntry(
        key="raster.terrain-rgb",
        status="covered",
        entrypoints=(
            "honua_sdk.protocols.TerrainClient.terrain_rgb_metadata",
            "honua_sdk.protocols.TerrainClient.terrain_rgb_tile",
            "honua_sdk.protocols.AsyncTerrainClient.terrain_rgb_metadata",
            "honua_sdk.protocols.AsyncTerrainClient.terrain_rgb_tile",
            "honua_sdk.protocols.decode_terrain_rgb",
            "honua_sdk.HonuaClient.terrain",
            "honua_sdk.AsyncHonuaClient.terrain",
        ),
    ),
    CoverageEntry(
        key="routing.solve",
        status="covered",
        entrypoints=(
            "honua_sdk.protocols.RoutingClient",
            "honua_sdk.protocols.AsyncRoutingClient",
            "honua_sdk.protocols.RoutingClient.closest_facility",
            "honua_sdk.protocols.AsyncRoutingClient.closest_facility",
            "honua_sdk.AsyncHonuaClient.routing",
        ),
    ),
    CoverageEntry(
        key="serve.geoservices-geocodeserver",
        status="covered",
        entrypoints=(
            "honua_sdk.geocoding.HonuaGeocodingClient",
            "honua_sdk.async_geocoding.AsyncHonuaGeocodingClient",
            "honua_sdk.HonuaClient.geocoder",
            "honua_sdk.AsyncHonuaClient.geocoder",
        ),
    ),
    CoverageEntry(
        key="serve.geoservices-vectortileserver",
        status="covered",
        entrypoints=(
            "honua_sdk.protocols.VectorTileServerClient",
            "honua_sdk.protocols.AsyncVectorTileServerClient",
            "honua_sdk.HonuaClient.vector_tiles",
            "honua_sdk.AsyncHonuaClient.vector_tiles",
        ),
    ),
    CoverageEntry(
        key="serve.terrain-quantized-mesh",
        status="covered",
        entrypoints=(
            "honua_sdk.protocols.TerrainClient.quantized_mesh_metadata",
            "honua_sdk.protocols.TerrainClient.quantized_mesh_tile",
            "honua_sdk.protocols.AsyncTerrainClient.quantized_mesh_metadata",
            "honua_sdk.protocols.AsyncTerrainClient.quantized_mesh_tile",
            "honua_sdk.HonuaClient.terrain",
            "honua_sdk.AsyncHonuaClient.terrain",
        ),
    ),
    CoverageEntry(
        key="serve.vector-tiles",
        status="covered",
        entrypoints=(
            "honua_sdk.protocols.PmtilesClient",
            "honua_sdk.protocols.AsyncPmtilesClient",
            "honua_sdk.HonuaClient.pmtiles",
            "honua_sdk.AsyncHonuaClient.pmtiles",
            "honua_sdk.protocols.VectorTileServerClient",
            "honua_sdk.protocols.AsyncVectorTileServerClient",
            "honua_sdk.HonuaClient.vector_tiles",
            "honua_sdk.AsyncHonuaClient.vector_tiles",
        ),
    ),
    CoverageEntry(
        key="serve.ogc-api-features",
        status="covered",
        entrypoints=(
            "honua_sdk.ogc.HonuaOgcFeatures",
            "honua_sdk.ogc.HonuaOgcFeatureCollection",
            "honua_sdk.ogc.AsyncHonuaOgcFeatures",
            "honua_sdk.ogc.AsyncHonuaOgcFeatureCollection",
        ),
    ),
    CoverageEntry(
        key="serve.ogc-api-maps",
        status="covered",
        entrypoints=("honua_sdk.protocols.OgcMapsClient", "honua_sdk.protocols.AsyncOgcMapsClient"),
    ),
    CoverageEntry(
        key="serve.ogc-api-tiles",
        status="covered",
        entrypoints=(
            "honua_sdk.protocols.OgcTilesClient.tile",
            "honua_sdk.protocols.AsyncOgcTilesClient.tile",
        ),
    ),
    CoverageEntry(
        key="serve.ogc-api-coverages",
        status="covered",
        entrypoints=(
            "honua_sdk.protocols.OgcCoveragesClient",
            "honua_sdk.protocols.AsyncOgcCoveragesClient",
            "honua_sdk.protocols.OgcCoveragesClient.get_coverage",
            "honua_sdk.protocols.AsyncOgcCoveragesClient.get_coverage",
        ),
    ),
    CoverageEntry(
        key="serve.wcs",
        status="covered",
        entrypoints=(
            "honua_sdk.protocols.WcsClient",
            "honua_sdk.protocols.AsyncWcsClient",
            "honua_sdk.AsyncHonuaClient.wcs",
        ),
    ),
    CoverageEntry(
        key="serve.ogc-api-records",
        status="covered",
        entrypoints=(
            "honua_sdk.protocols.OgcRecordsClient",
            "honua_sdk.protocols.OgcRecordsCollectionClient",
            "honua_sdk.protocols.AsyncOgcRecordsClient",
            "honua_sdk.protocols.AsyncOgcRecordsCollectionClient",
        ),
    ),
    CoverageEntry(
        key="process.ogc-api-processes",
        status="covered",
        entrypoints=("honua_sdk.geoprocessing.HonuaGeoprocessing", "honua_sdk.geoprocessing.AsyncHonuaGeoprocessing"),
    ),
    CoverageEntry(
        key="serve.stac",
        status="covered",
        entrypoints=("honua_sdk.protocols.StacClient", "honua_sdk.protocols.AsyncStacClient"),
    ),
    CoverageEntry(
        key="serve.wfs",
        status="covered",
        entrypoints=("honua_sdk.protocols.WfsClient", "honua_sdk.protocols.AsyncWfsClient"),
    ),
    CoverageEntry(
        key="serve.wms",
        status="covered",
        entrypoints=("honua_sdk.protocols.WmsClient", "honua_sdk.protocols.AsyncWmsClient"),
    ),
    CoverageEntry(
        key="serve.wmts",
        status="covered",
        entrypoints=("honua_sdk.protocols.WmtsClient", "honua_sdk.protocols.AsyncWmtsClient"),
    ),
)
