"""Root client, portal, temporal, static map, scene, terrain, elevation, geocoding, and routing cases."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from scripts._conformance_surfaces import build_cases, SEED_BBOX, SurfaceCase, items, mapping, require, require_png

if TYPE_CHECKING:
    from honua_sdk import HonuaClient
    from scripts._conformance import ConformanceTarget, FixtureBundle

_SCENE = "cert-browser-polygons"
_RASTER_DATASET = 2000
_RASTER_POINT = (-122.42, 37.77)
_RASTER_LINE = "LINESTRING(-122.43 37.76, -122.41 37.78)"
_ALPHA_ADDRESS = "100 Alpha Street, San Francisco, CA, 94112"
_ROUTE_START, _ROUTE_END = (-122.49, 37.71), (-122.475, 37.72)
_PORTAL_ITEM = "svc-browser-compat-feature"
_SEEDED_FEATURE_COUNT = 2
_QUANTIZED_MESH_HEADER_BYTES = 88
_SEEDED_ELEVATION_METERS = 180.0
_PROFILE_SAMPLE_COUNT = 5
_BATCH_GEOCODE_COUNT = 2
_SEEDED_ROUTE_MINUTES = 3.5
_SERVICE_AREA_BREAK_MINUTES = 5.0


def _readiness(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    payload = client.readiness()
    require(payload.get("raw") == "Ready" or payload.get("status") in {"Healthy", "Ready"}, f"not ready: {payload}")
    return {"readiness": payload}


def _capabilities(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    capabilities = client.capabilities()
    require("geoservices-feature-service" in capabilities.protocols, "capabilities omit the FeatureServer protocol")
    require(capabilities.features.get("readiness") is True, "capabilities do not advertise readiness")
    return {"protocols": sorted(capabilities.protocols)}


def _query_arrow(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    table = client.query_arrow(target.service_id, target.layer_id)
    require(table.num_rows >= _SEEDED_FEATURE_COUNT and "name" in table.column_names, "Arrow result lacks the seeded rows")
    require({"alpha", "beta"} <= set(table.column("name").to_pylist()), "Arrow result lacks alpha/beta")
    return {"rows": table.num_rows, "columns": table.column_names}


def _query_parquet(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    table = client.query_parquet(target.service_id, target.layer_id, where="name = 'alpha'")
    require(table.num_rows == 1 and table.column("name").to_pylist() == ["alpha"], "Parquet where did not filter")
    return {"rows": table.num_rows, "schema": [field.name for field in table.schema]}


def _portal_info(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    info = client.portal().info()
    require(info.auth_info is not None and info.auth_info.is_token_based_security, "portal is not token based")
    return {"token_services_url": info.auth_info.token_services_url}


def _portal_self(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    portal = client.portal().portal_self()
    require(portal.is_portal and portal.user is not None and portal.user.username, "portal self has no user")
    return {"name": portal.name, "user": portal.user.username}


def _portal_search(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    result = client.portal().search("browser_compat")
    ids = [item.id for item in result.results]
    require(_PORTAL_ITEM in ids, f"portal search did not find {_PORTAL_ITEM}: {ids}")
    return {"total": result.total, "ids": ids}


def _portal_item(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    item = client.portal().item(_PORTAL_ITEM)
    require(item.type == "Feature Service" and str(item.url).endswith("/browser_compat/FeatureServer"),
            "portal item is not the browser_compat feature service")
    return {"title": item.title, "type": item.type}


def _portal_item_data(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    data = client.portal().item_data(_PORTAL_ITEM)
    require(data.get("id") == _PORTAL_ITEM, "portal item data describes another item")
    return {"keys": sorted(data)}


def _portal_token(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    require(target.api_key, "portal token generation needs the seeded admin credential")
    credential = client.portal().generate_token("admin", str(target.api_key))
    require(credential.token and credential.expires > 0, "generateToken returned no usable token")
    return {"expires": credential.expires, "ssl": credential.ssl}


def _temporal_layer() -> Any:
    from honua_sdk.protocols import TemporalLayerRef

    return TemporalLayerRef("test_service", 0)


def _temporal_capabilities(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    capability = client.temporal().capabilities(_temporal_layer())
    require(capability.supports_history and capability.temporal_column == "created_at", "layer is not history-capable")
    return {"current_generation": capability.current_generation, "cursor_kind": capability.cursor_kind}


def _temporal_as_of(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    result = client.temporal().query_as_of(_temporal_layer())
    names = {feature.attributes.get("name") for feature in result.features}
    require({"alpha", "beta"} <= names, f"as-of state lacks the seeded features: {names}")
    return {"generation": result.resolved_generation, "feature_count": len(result.features)}


def _temporal_diff(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    from honua_sdk.protocols import TemporalCheckpoint, TemporalDiffQuery

    diff = client.temporal().diff(_temporal_layer(), TemporalDiffQuery(TemporalCheckpoint.at_generation(1)))
    require(diff.changes, "diff from generation 1 reports no changes")
    return {"change_count": len(diff.changes)}


def _temporal_timeline(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    timeline = client.temporal().feature_timeline(_temporal_layer(), 1)
    require(timeline.object_id == 1 and timeline.revisions, "feature 1 has no history")
    require(timeline.revisions[0].operation == "Insert", "feature 1 history does not start with its insert")
    return {"revisions": len(timeline.revisions)}


def _rollback_plan(client: HonuaClient) -> Any:
    from honua_sdk.protocols import TemporalCheckpoint

    current = client.temporal().capabilities(_temporal_layer()).current_generation
    return client.temporal().plan_rollback(_temporal_layer(), TemporalCheckpoint.at_generation(current))


def _temporal_plan(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    plan = _rollback_plan(client)
    require(plan.state == "Supported" and plan.affected_feature_count == 0, "rollback to current is not a no-op")
    return {"findings": [finding.code for finding in plan.validation_findings]}


def _temporal_execute(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    from honua_sdk.protocols import TemporalRollbackApproval

    job = client.temporal().execute_rollback(_rollback_plan(client), TemporalRollbackApproval(reason="certification"))
    require(job.job_id and job.status in {"Queued", "Running", "Succeeded"}, f"rollback job not accepted: {job}")
    return {"job_status": job.status}


def _static_request(target: ConformanceTarget) -> Any:
    from honua_sdk.protocols import StaticMapBbox, StaticMapRequest

    return StaticMapRequest(service_id=target.service_id, bbox=StaticMapBbox(*SEED_BBOX))


def _static_url(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    url = client.static_map().url(_static_request(target))
    require(url.endswith("/static/test_service/bbox/-122.5,37.7,-122.35,37.84/600x400.png"), f"static url {url}")
    return {"url": url}


def _static_fetch(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    image = client.static_map().fetch(_static_request(target))
    return {"png_bytes": require_png(image.content, "static map is not a PNG")}


def _scenes_list(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    ids = [scene.id for scene in client.scenes().list_scenes()]
    require(_SCENE in ids, f"scene catalog does not list {_SCENE}")
    return {"scene_ids": ids}


def _scenes_get(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    scene = client.scenes().get_scene(_SCENE)
    require(scene.id == _SCENE and scene.tileset is not None and scene.tileset.kind == "3d-tiles", "scene lacks tiles")
    return {"name": scene.name}


def _scenes_resolve(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    resolution = client.scenes().resolve_scene(_SCENE)
    require(str(resolution.tileset_url).endswith(f"/scenes/{_SCENE}/tileset.json"), "scene resolves elsewhere")
    return {"endpoints": [endpoint.kind for endpoint in resolution.endpoints]}


def _scenes_tileset(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    tileset = mapping(client.scenes().get_tileset(_SCENE), "tileset is not an object")
    require(mapping(tileset.get("asset"), "tileset has no asset").get("version") and tileset.get("root"),
            "tileset is not a 3D Tiles document")
    return {"geometric_error": tileset.get("geometricError")}


def _scenes_tile(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    tile = client.scenes().fetch_tile(_SCENE, "tile_0000.glb")
    require(tile.content[:4] == b"glTF", "scene tile is not binary glTF")
    return {"bytes": len(tile.content)}


def _terrain_coord() -> Any:
    from honua_sdk.protocols import TerrainTileCoord

    return TerrainTileCoord(0, 0, 0)


def _terrain_rgb_metadata(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    metadata = client.terrain().terrain_rgb_metadata(_RASTER_DATASET)
    require(metadata.format == "terrain-rgb" and metadata.tiles, "terrain-rgb metadata has no tiles")
    return {"encoding": metadata.encoding.encoding_type}


def _terrain_rgb_tile(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    tile = client.terrain().terrain_rgb_tile(_RASTER_DATASET, _terrain_coord())
    return {"png_bytes": require_png(tile.content, "terrain-rgb tile is not a PNG")}


def _qm_metadata(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    metadata = client.terrain().quantized_mesh_metadata(_RASTER_DATASET)
    require(metadata.format == "quantized-mesh-1.0" and metadata.available, "no quantized-mesh availability")
    return {"max_zoom": metadata.max_zoom}


def _qm_tile(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    tile = client.terrain().quantized_mesh_tile(_RASTER_DATASET, _terrain_coord())
    require(len(tile.content) > _QUANTIZED_MESH_HEADER_BYTES, "quantized-mesh tile is shorter than its header")
    return {"bytes": len(tile.content)}


def _terrain_value(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    from honua_sdk.protocols import ElevationPointQuery

    value = client.terrain().elevation_value(_RASTER_DATASET, ElevationPointQuery(*_RASTER_POINT))
    require(not value.no_data and value.elevation == _SEEDED_ELEVATION_METERS, f"terrain value {value.elevation} is not the seeded 180")
    return {"elevation": value.elevation}


def _terrain_profile(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    from honua_sdk.protocols import ElevationProfileQuery

    profile = client.terrain().elevation_profile(
        _RASTER_DATASET, ElevationProfileQuery(_RASTER_LINE, sample_count=_PROFILE_SAMPLE_COUNT)
    )
    require(profile.sample_count == _PROFILE_SAMPLE_COUNT and not profile.is_all_no_data, "terrain profile sampled no data")
    return {"line_length_meters": profile.line_length_meters}


def _elevation_value(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    value = client.elevation().value(str(_RASTER_DATASET), x=_RASTER_POINT[0], y=_RASTER_POINT[1])
    require(not value.no_data and value.elevation == _SEEDED_ELEVATION_METERS, f"elevation {value.elevation} is not the seeded 180")
    return {"elevation": value.elevation}


def _elevation_profile(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    profile = client.elevation().profile(str(_RASTER_DATASET), line=_RASTER_LINE, sample_count=_PROFILE_SAMPLE_COUNT)
    require(len(profile.samples) == _PROFILE_SAMPLE_COUNT and not profile.is_all_no_data, "elevation profile sampled no data")
    return {"samples": len(profile.samples)}


def _forward_geocode(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    results = client.geocoder().forward_geocode("100 Alpha Street")
    require(results and results[0].address == _ALPHA_ADDRESS, "forward geocode missed the seeded address")
    require((results[0].longitude, results[0].latitude) == _ROUTE_START, "forward geocode location differs")
    return {"score": results[0].score}


def _reverse_geocode(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    result = client.geocoder().reverse_geocode(_ROUTE_START[1], _ROUTE_START[0])
    require(result.address == _ALPHA_ADDRESS, f"reverse geocode returned {result.address}")
    return {"address": result.address}


def _suggest(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    suggestions = client.geocoder().suggest("100 alp")
    require(any(item.text == _ALPHA_ADDRESS and item.magic_key for item in suggestions), "no alpha suggestion")
    return {"suggestions": [item.text for item in suggestions]}


def _batch_geocode(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    batch = client.geocoder().batch_geocode(["100 Alpha Street", "200 Beta Avenue"])
    matched = [location.address for location in batch.locations if location.matched]
    require(len(matched) == _BATCH_GEOCODE_COUNT and _ALPHA_ADDRESS in matched, f"batch geocode matched {matched}")
    return {"matched": matched}


def _routing_info(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    info = client.routing().service_info()
    require(info.route_layers and info.service_area_layers and info.od_cost_matrix_layers, "routing lacks layers")
    return {"route_layers": list(info.route_layers)}


def _route_solve(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    routes = items(list(client.routing().solve([_ROUTE_START, _ROUTE_END]).routes), "no route solved")
    require(routes[0].total_travel_time_minutes == _SEEDED_ROUTE_MINUTES, "route cost differs from the seeded west+north edges")
    return {"minutes": routes[0].total_travel_time_minutes}


def _service_area(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    polygons = items(list(client.routing().service_area([_ROUTE_START], [5]).polygons), "no service area")
    require(polygons[0].to_break == _SERVICE_AREA_BREAK_MINUTES and polygons[0].rings, "service area polygon is empty")
    return {"polygons": len(polygons)}


def _closest_facility(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    routes = items(list(client.routing().closest_facility([_ROUTE_START], [_ROUTE_END]).routes), "no facility route")
    require(routes[0].facility_rank == 1 and routes[0].total_travel_time_minutes == _SEEDED_ROUTE_MINUTES, "closest facility differs")
    return {"minutes": routes[0].total_travel_time_minutes}


def _od_cost_matrix(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    entries = items(list(client.routing().od_cost_matrix([_ROUTE_START], [_ROUTE_END]).entries), "no OD entries")
    require(entries[0].total_time_minutes == _SEEDED_ROUTE_MINUTES, "OD cost differs from the seeded network")
    return {"entries": len(entries)}


_TEMPORAL = "/api/v1/temporal/services/test_service/layers/0"
_SCENES = f"/api/scenes/{_SCENE}"
_TERRAIN = f"/terrain/{_RASTER_DATASET}"
_GEOCODE = "/rest/services/World/GeocodeServer"
_NA = "/rest/services/Routing/NAServer"
CASES: tuple[SurfaceCase, ...] = build_cases("metadata", (
    ("sdk-root", "readiness", _readiness, "readiness", "/healthz/ready"),
    ("sdk-root", "capabilities", _capabilities, "capabilities", "/api/v1/capabilities"),
    ("portal-sharing", "info", _portal_info, "portal().info", "/sharing/rest/info"),
    ("portal-sharing", "portal-self", _portal_self, "portal().portal_self", "/sharing/rest/portals/self"),
    ("portal-sharing", "search", _portal_search, "portal().search", "/sharing/rest/search"),
    ("portal-sharing", "item", _portal_item, "portal().item", f"/sharing/rest/content/items/{_PORTAL_ITEM}"),
    ("portal-sharing", "item-data", _portal_item_data,
     "portal().item_data", f"/sharing/rest/content/items/{_PORTAL_ITEM}/data"),
    ("portal-sharing", "generate-token", _portal_token, "portal().generate_token", "/sharing/rest/generateToken"),
    ("temporal", "capabilities", _temporal_capabilities, "temporal().capabilities", _TEMPORAL + "/capabilities"),
    ("temporal", "query-as-of", _temporal_as_of, "temporal().query_as_of", _TEMPORAL + "/asof"),
    ("temporal", "diff", _temporal_diff, "temporal().diff", _TEMPORAL + "/diff"),
    ("temporal", "feature-timeline", _temporal_timeline,
     "temporal().feature_timeline", _TEMPORAL + "/features/1/timeline"),
    ("temporal", "plan-rollback", _temporal_plan, "temporal().plan_rollback", _TEMPORAL + "/rollback/plan"),
    ("temporal", "execute-rollback", _temporal_execute, "temporal().execute_rollback", _TEMPORAL + "/rollback/execute"),
    ("static-map", "url", _static_url, "static_map().url", "/static/{service}/bbox"),
    ("scenes", "list-scenes", _scenes_list, "scenes().list_scenes", "/api/scenes"),
    ("scenes", "get-scene", _scenes_get, "scenes().get_scene", _SCENES),
    ("scenes", "resolve-scene", _scenes_resolve, "scenes().resolve_scene", _SCENES + "/resolve"),
    ("scenes", "get-tileset", _scenes_tileset, "scenes().get_tileset", f"/scenes/{_SCENE}/tileset.json"),
    ("terrain", "terrain-rgb-metadata", _terrain_rgb_metadata,
     "terrain().terrain_rgb_metadata", _TERRAIN + "/terrain-rgb.json"),
    ("terrain", "quantized-mesh-metadata", _qm_metadata, "terrain().quantized_mesh_metadata", _TERRAIN + "/layer.json"),
    ("terrain", "elevation-value", _terrain_value, "terrain().elevation_value", "/elevation/2000/value"),
    ("terrain", "elevation-profile", _terrain_profile, "terrain().elevation_profile", "/elevation/2000/profile"),
    ("elevation", "value", _elevation_value, "elevation().value", "/elevation/2000/value"),
    ("elevation", "profile", _elevation_profile, "elevation().profile", "/elevation/2000/profile"),
    ("geoservices-geocodeserver", "forward-geocode", _forward_geocode,
     "geocoder().forward_geocode", _GEOCODE + "/findAddressCandidates"),
    ("geoservices-geocodeserver", "reverse-geocode", _reverse_geocode,
     "geocoder().reverse_geocode", _GEOCODE + "/reverseGeocode"),
    ("geoservices-geocodeserver", "suggest", _suggest, "geocoder().suggest", _GEOCODE + "/suggest"),
    ("geoservices-geocodeserver", "batch-geocode", _batch_geocode,
     "geocoder().batch_geocode", _GEOCODE + "/geocodeAddresses"),
    ("routing", "service-info", _routing_info, "routing().service_info", _NA),
    ("routing", "solve", _route_solve, "routing().solve", _NA + "/Route/solve"),
    ("routing", "service-area", _service_area, "routing().service_area", _NA + "/ServiceArea/solveServiceArea"),
    ("routing", "closest-facility", _closest_facility,
     "routing().closest_facility", _NA + "/ClosestFacility/solveClosestFacility"),
    ("routing", "od-cost-matrix", _od_cost_matrix, "routing().od_cost_matrix", _NA + "/ODCostMatrix/solveODCostMatrix"),
)) + build_cases("media", (
    ("sdk-root", "query-arrow", _query_arrow, "query_arrow", "/rest/services/{service}/FeatureServer/{layer}/query"),
    ("sdk-root", "query-parquet", _query_parquet,
     "query_parquet", "/rest/services/{service}/FeatureServer/{layer}/query"),
    ("static-map", "fetch", _static_fetch, "static_map().fetch", "/static/{service}/bbox"),
    ("scenes", "fetch-tile", _scenes_tile, "scenes().fetch_tile", f"/scenes/{_SCENE}/tile_0000.glb"),
    ("terrain", "terrain-rgb-tile", _terrain_rgb_tile, "terrain().terrain_rgb_tile", _TERRAIN + "/0/0/0.png"),
    ("terrain", "quantized-mesh-tile", _qm_tile, "terrain().quantized_mesh_tile", _TERRAIN + "/0/0/0.terrain"),
))
