"""Curated SDK capability coverage inventory for ``scripts/gen_sdk_coverage.py``."""

from __future__ import annotations

import dataclasses


@dataclasses.dataclass(frozen=True)
class CoverageEntry:
    key: str
    status: str  # "covered" | "partial"
    entrypoints: tuple[str, ...]
    note: str | None = None


# Hand-curated coverage inventory.
#
# Each entry maps a canonical honua-server capability key to what this
# repository's *client* source actually implements. This is a client SDK,
# so "covered" means "the SDK has a surface that talks to that server
# capability", not that the capability is implemented server-side.
#
# Every capability NOT listed here is intentionally omitted (status "none",
# never padded) -- e.g. ``dr.*``, ``caching.*``, ``collaboration.*``,
# ``enrichment.*``, ``provider.*``, ``plugin.*``, and untouched ``identity.*``
# protocols (SAML, SCIM, mTLS) that this SDK has no client surface for yet.
COVERAGE: tuple[CoverageEntry, ...] = (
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
    CoverageEntry(
        key="serve.odata",
        status="partial",
        entrypoints=("honua_sdk.protocols.ODataClient", "honua_sdk.protocols.AsyncODataClient"),
        note=(
            "Read/query only (service_document, metadata, layers, features, "
            "and pagination helpers). No create/update/delete entity-set "
            "operations are implemented, so the write half of 'query and "
            "edit features through OData v4' is not covered."
        ),
    ),
    CoverageEntry(
        key="serve.3d-tiles-scene",
        status="covered",
        entrypoints=(
            "honua_sdk.protocols.SceneClient",
            "honua_sdk.protocols.AsyncSceneClient",
            "honua_sdk.protocols.enumerate_tileset_contents",
            "honua_sdk.protocols.parse_scene_package_manifest",
        ),
    ),
    CoverageEntry(
        key="serve.i3s-scene",
        status="partial",
        entrypoints=("honua_sdk.protocols.SceneClient.resolve_scene", "honua_sdk.protocols.SceneClient.fetch_tile"),
        note=(
            "I3S-tagged scene endpoints resolve and fetch as opaque bytes "
            "through the same generic scene-endpoint resolution used for 3D "
            "Tiles, but there is no I3S-specific scene-layer-package (.slpk) "
            "node/resource-tree parsing -- only the 3D Tiles tileset.json "
            "walker (enumerate_tileset_contents) is implemented."
        ),
    ),
    CoverageEntry(
        key="scene.catalog",
        status="covered",
        entrypoints=("honua_sdk.protocols.SceneClient.list_scenes", "honua_sdk.protocols.SceneClient.get_scene"),
    ),
    CoverageEntry(
        key="serve.elevation",
        status="covered",
        entrypoints=("honua_sdk.protocols.ElevationClient", "honua_sdk.protocols.AsyncElevationClient"),
    ),
    CoverageEntry(
        key="geocoding.forward",
        status="covered",
        entrypoints=(
            "honua_sdk.geocoding.HonuaGeocodingClient.forward_geocode",
            "honua_sdk.async_geocoding.AsyncHonuaGeocodingClient.forward_geocode",
        ),
    ),
    CoverageEntry(
        key="geocoding.reverse",
        status="covered",
        entrypoints=(
            "honua_sdk.geocoding.HonuaGeocodingClient.reverse_geocode",
            "honua_sdk.async_geocoding.AsyncHonuaGeocodingClient.reverse_geocode",
        ),
    ),
    CoverageEntry(
        "geocoding.batch", "covered",
        ("honua_sdk.geocoding.HonuaGeocodingClient.batch_geocode", "honua_sdk.async_geocoding.AsyncHonuaGeocodingClient.batch_geocode"),
    ),
    CoverageEntry(
        "analytics.h3", "covered",
        (
            "honua_sdk.ogc.HonuaOgcFeatures.h3", "honua_sdk.ogc.AsyncHonuaOgcFeatures.h3",
            "honua_sdk.protocols.GeoServicesFeatureServerClient.query_h3", "honua_sdk.protocols.AsyncGeoServicesFeatureServerClient.query_h3",
        ),
    ),
    CoverageEntry(
        "analytics.spatial-join", "covered",
        ("honua_sdk.geoprocessing.HonuaGeoprocessing.spatial_join", "honua_sdk.geoprocessing.AsyncHonuaGeoprocessing.spatial_join"),
    ),
    CoverageEntry(
        "analytics.clustering", "partial",
        ("honua_sdk.geoprocessing.HonuaGeoprocessing.cluster", "honua_sdk.geoprocessing.AsyncHonuaGeoprocessing.cluster"),
        note="Managed OGC API Processes clustering (analytics.cluster-managed); FeatureServer clustering not wrapped.",
    ),
    CoverageEntry(
        "analytics.density", "partial",
        ("honua_sdk.geoprocessing.HonuaGeoprocessing.density", "honua_sdk.geoprocessing.AsyncHonuaGeoprocessing.density"),
        note="Managed OGC API Processes density binning (analytics.density-managed); FeatureServer density not wrapped.",
    ),
    CoverageEntry(
        "analytics.viewshed", "partial",
        ("honua_sdk.geoprocessing.HonuaGeoprocessing.viewshed", "honua_sdk.geoprocessing.AsyncHonuaGeoprocessing.viewshed"),
        note="OGC API Processes surface.viewshed DEM visibility; scene elevation viewshed endpoint is separate.",
    ),
    CoverageEntry(
        key="discovery.capability-manifest",
        status="covered",
        entrypoints=(
            "honua_sdk.AsyncHonuaClient.capabilities",
            "honua_admin.AsyncHonuaAdminClient.get_capabilities",
            "honua_admin.AsyncHonuaAdminClient.get_capability_flags",
            "honua_admin.AsyncHonuaAdminClient.check_compatibility",
        ),
    ),
    CoverageEntry(
        key="admin.control-plane",
        status="covered",
        entrypoints=(
            "honua_admin.AsyncHonuaAdminClient",
            "honua_admin.HonuaAdminClient",
            "honua_admin.SchedulesClient",
            "honua_admin.AsyncSchedulesClient",
            "honua_admin.raw.AsyncRawAdminClient",
            "honua_admin.raw.RawAdminClient",
        ),
    ),
    CoverageEntry(
        key="operations.proposals",
        status="covered",
        entrypoints=(
            "honua_admin.HonuaAdminClient.proposals",
            "honua_admin.AsyncHonuaAdminClient.proposals",
        ),
    ),
    CoverageEntry(
        key="alerts.evaluation",
        status="covered",
        entrypoints=(
            "honua_admin.AlertsClient",
            "honua_admin.AsyncAlertsClient",
            "honua_admin.HonuaAdminClient.alerts",
            "honua_admin.AsyncHonuaAdminClient.alerts",
        ),
    ),
    CoverageEntry(
        key="alerts.enter-exit",
        status="covered",
        entrypoints=(
            "honua_admin.AlertsClient.create_zone",
            "honua_admin.AlertsClient.create_rule",
            "honua_admin.AsyncAlertsClient.create_zone",
            "honua_admin.AsyncAlertsClient.create_rule",
        ),
    ),
    CoverageEntry(
        key="alerts.dwell",
        status="covered",
        entrypoints=(
            "honua_admin.AlertsClient.create_rule",
            "honua_admin.AsyncAlertsClient.create_rule",
            "honua_admin.AlertRuleRequest",
        ),
    ),
    CoverageEntry(
        key="alerts.threshold",
        status="covered",
        entrypoints=(
            "honua_admin.AlertsClient.create_rule",
            "honua_admin.AsyncAlertsClient.create_rule",
            "honua_admin.AlertRuleRequest",
        ),
    ),
    CoverageEntry(
        key="channels.webhook",
        status="covered",
        entrypoints=(
            "honua_admin.WebhookChannelsClient",
            "honua_admin.AsyncWebhookChannelsClient",
            "honua_admin.WebhookDestinationConfig",
            "honua_admin.HonuaAdminClient.webhooks",
            "honua_admin.AsyncHonuaAdminClient.webhooks",
        ),
    ),
    CoverageEntry(
        key="fieldops.offline-sync",
        status="partial",
        entrypoints=(
            "honua_sdk.protocols.ReplicaSyncClient",
            "honua_sdk.protocols.AsyncReplicaSyncClient",
            "honua_sdk.protocols.LocalReplicaStore",
            "honua_sdk.HonuaClient.replica_sync",
            "honua_sdk.AsyncHonuaClient.replica_sync",
        ),
        note=(
            "Covers GeoServices FeatureServer replica lifecycle and delta sync "
            "(create, extract changes, synchronize, push/pull), SQLite "
            "LocalReplicaStore, and gRPC paged replica sync. Disconnected "
            "field-form packages and FieldCollection cursors are not wrapped."
        ),
    ),
    CoverageEntry(
        key="streaming.feature-subscriptions",
        status="partial",
        entrypoints=(
            "honua_sdk.AsyncFeatureStreamClient",
            "honua_sdk.AsyncHonuaClient.feature_stream",
            "honua_sdk.AsyncHonuaClient.realtime",
        ),
        note=(
            "Covers asynchronous WebSocket real-time feature subscriptions, "
            "snapshots, reconnect policies, and resume cursors via "
            "AsyncFeatureStreamClient. Synchronous streaming and SSE transport "
            "fallback are not yet exposed."
        ),
    ),
    CoverageEntry(
        key="ai.agent-operations",
        status="partial",
        entrypoints=(
            "honua_sdk.agent_tools.ToolRegistry",
            "honua_sdk.agent_tools.HonuaAgentToolkit",
            "honua_sdk.agent_tools.AgentSafetyPolicy",
            "honua_sdk.agent_tools.adapters.to_langchain_tools",
            "honua_sdk.agent_tools.adapters.to_pydantic_ai_tools",
        ),
        note=(
            "Covers client-side governed agent tool schemas, safety policy "
            "guardrails, read-only/approval checks, and LangChain/PydanticAI/MCP "
            "adapters. Server-side spec apply and natural-language grounding "
            "endpoints are not wrapped."
        ),
    ),
    CoverageEntry(
        key="ai.mcp-discovery",
        status="partial",
        entrypoints=(
            "honua_sdk.agent_tools.ToolRegistry.to_mcp_tools",
            "honua_sdk.agent_tools.adapters.create_mcp_tool_handlers",
            "honua_sdk.agent_tools.adapters.register_mcp_tools",
        ),
        note=(
            "Covers MCP tool descriptor generation and mounting governed "
            "discovery/query tools onto FastMCP or mcp.server.Server instances. "
            "A standalone MCP HTTP/SSE client is not yet exposed."
        ),
    ),
    CoverageEntry(
        key="identity.oidc",
        status="partial",
        entrypoints=(
            "honua_sdk.OidcDiscovery",
            "honua_sdk.OAuth2PkceAuthProvider",
            "honua_sdk.AsyncOAuth2PkceAuthProvider",
            "honua_sdk.ClientCredentialsAuthProvider",
            "honua_sdk.AsyncClientCredentialsAuthProvider",
            "honua_sdk.DeviceCodeAuthProvider",
            "honua_sdk.AsyncDeviceCodeAuthProvider",
        ),
        note=(
            "Covers client-side OIDC discovery and OAuth2 Authorization Code + "
            "PKCE, Client Credentials, and Device Code auth providers with "
            "automatic token refresh. Control-plane OIDC provider registration "
            "is only reachable through honua_admin.raw."
        ),
    ),
    CoverageEntry(
        key="styling.ogc-api-styles",
        status="covered",
        entrypoints=(
            "honua_admin.AsyncHonuaAdminClient.list_styles",
            "honua_admin.AsyncHonuaAdminClient.get_stylesheet",
            "honua_admin.AsyncHonuaAdminClient.get_style_metadata",
            "honua_admin.AsyncHonuaAdminClient.update_style",
        ),
    ),
    CoverageEntry(
        key="ops.health",
        status="covered",
        entrypoints=("honua_sdk.AsyncHonuaClient.readiness",),
    ),
    CoverageEntry(
        key="identity.portal-token",
        status="covered",
        entrypoints=(
            "honua_sdk.portal.HonuaPortalClient.generate_token",
            "honua_sdk.async_portal.AsyncHonuaPortalClient.generate_token",
        ),
    ),
    CoverageEntry(
        key="identity.portal-sharing",
        status="covered",
        entrypoints=(
            "honua_sdk.portal.HonuaPortalClient",
            "honua_sdk.async_portal.AsyncHonuaPortalClient",
            "honua_sdk.AsyncHonuaClient.portal",
        ),
    ),
    CoverageEntry(
        key="import.file",
        status="covered",
        entrypoints=("honua_admin.HonuaAdminClient.import_dataset", "honua_admin.AsyncHonuaAdminClient.import_dataset", "honua_admin.HonuaAdminClient.upload_file", "honua_admin.AsyncHonuaAdminClient.upload_file"),
    ),
    CoverageEntry(
        key="printing.layout-templates",
        status="covered",
        entrypoints=("honua_sdk.protocols.PrintingClient.list_templates", "honua_sdk.protocols.AsyncPrintingClient.list_templates", "honua_sdk.HonuaClient.printing", "honua_sdk.AsyncHonuaClient.printing"),
    ),
    CoverageEntry(
        key="printing.pdf-output",
        status="covered",
        entrypoints=("honua_sdk.protocols.PrintingClient.export_map", "honua_sdk.protocols.AsyncPrintingClient.export_map", "honua_sdk.HonuaClient.printing", "honua_sdk.AsyncHonuaClient.printing"),
    ),
    CoverageEntry(
        key="staticmap.high-dpi",
        status="covered",
        entrypoints=("honua_sdk.protocols.StaticMapClient", "honua_sdk.protocols.AsyncStaticMapClient", "honua_sdk.HonuaClient.static_map", "honua_sdk.AsyncHonuaClient.static_map"),
    ),
    CoverageEntry(
        key="staticmap.large-dimensions",
        status="covered",
        entrypoints=("honua_sdk.protocols.StaticMapClient", "honua_sdk.protocols.AsyncStaticMapClient"),
    ),
    CoverageEntry(
        key="staticmap.rich-overlays",
        status="covered",
        entrypoints=("honua_sdk.protocols.StaticMapClient", "honua_sdk.protocols.AsyncStaticMapClient"),
    ),
    CoverageEntry(
        key="temporal.extent-discovery",
        status="covered",
        entrypoints=(
            "honua_sdk.protocols.HonuaTemporalClient.capabilities",
            "honua_sdk.protocols.AsyncHonuaTemporalClient.capabilities",
            "honua_sdk.protocols.HonuaTemporalClient.feature_timeline",
            "honua_sdk.protocols.AsyncHonuaTemporalClient.feature_timeline",
        ),
    ),
    CoverageEntry(
        key="temporal.filtering",
        status="covered",
        entrypoints=("honua_sdk.protocols.HonuaTemporalClient", "honua_sdk.protocols.AsyncHonuaTemporalClient", "honua_sdk.HonuaClient.temporal", "honua_sdk.AsyncHonuaClient.temporal"),
    ),
)
