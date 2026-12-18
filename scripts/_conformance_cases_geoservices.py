"""GeoServices REST read cases: FeatureServer, MapServer, GeometryServer, VectorTileServer, printing."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from scripts._conformance_surfaces import (
    build_cases,
    SEED_BBOX,
    SEED_POINT,
    SurfaceCase,
    items,
    mapping,
    require,
    require_png,
)

if TYPE_CHECKING:
    from honua_sdk import HonuaClient
    from scripts._conformance import ConformanceTarget, FixtureBundle

_RELATIONS_SERVICE = "cert_relations"
_ATTACHMENT_LAYER, _ORIGIN_LAYER = 20, 21
_ATTACHMENTS = {9001: "inspection-a.txt", 9002: "inspection-b.txt"}
_RELATED = {9101: {9201, 9202}, 9102: {9203}}
_POINT_GEOMETRIES = {"geometryType": "esriGeometryPoint", "geometries": [{"x": SEED_POINT["x"], "y": SEED_POINT["y"]}]}
_EXTENT = {"xmin": SEED_BBOX[0], "ymin": SEED_BBOX[1], "xmax": SEED_BBOX[2], "ymax": SEED_BBOX[3],
           "spatialReference": {"wkid": 4326}}
_PROJECT_TOLERANCE = 0.01
_MIN_BUFFER_VERTICES = 8
_SIMPLIFIED_BOWTIE_RINGS = 2
_MAPBOX_STYLE_VERSION = 8


def _feature_metadata(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    metadata = mapping(client.feature_server(target.service_id).metadata(), "FeatureServer metadata is not an object")
    layers = items(metadata.get("layers"), "FeatureServer metadata lists no layers")
    require(any(layer.get("id") == target.layer_id for layer in layers), "seeded layer missing from service")
    return {"layer_ids": [layer.get("id") for layer in layers], "capabilities": metadata.get("capabilities")}


def _feature_attachments(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    result = client.feature_server(_RELATIONS_SERVICE).query_attachments(
        _ATTACHMENT_LAYER, object_ids=list(_ATTACHMENTS))
    names = {info.parent_object_id: info.name for info in result.infos}
    require(names == _ATTACHMENTS, f"queryAttachments returned {names}, not the seeded inspection files")
    return {"attachments": names}


def _feature_related(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    response = client.feature_server(_RELATIONS_SERVICE).query_related_records(
        _ORIGIN_LAYER, object_ids=list(_RELATED), relationship_id=1)
    groups = items(mapping(response, "queryRelatedRecords is not an object").get("relatedRecordGroups"),
                   "queryRelatedRecords returned no groups")
    actual = {group["objectId"]: {record["attributes"]["objectid"] for record in group["relatedRecords"]}
              for group in groups}
    require(actual == _RELATED, f"queryRelatedRecords returned {actual}, not the seeded relationship rows")
    return {"related": {key: sorted(value) for key, value in actual.items()}}


def _map_metadata(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    metadata = mapping(client.map_server(target.service_id).metadata(), "MapServer metadata is not an object")
    require(metadata.get("mapName") == target.service_id, "MapServer metadata names another map")
    return {"layer_count": len(items(metadata.get("layers"), "MapServer lists no layers"))}


def _map_layer_metadata(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    layer = mapping(client.map_server(target.service_id).layer_metadata(target.layer_id), "layer is not an object")
    require(layer.get("id") == target.layer_id and layer.get("geometryType") == "esriGeometryPoint",
            "MapServer layer metadata does not describe the seeded point layer")
    return {"name": layer.get("name")}


def _map_export(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    image = client.map_server(target.service_id).export(SEED_BBOX, size=(256, 256))
    return {"png_bytes": require_png(image, "MapServer export is not a PNG")}


def _map_identify(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    response = client.map_server(target.service_id).identify(
        geometry={"x": SEED_POINT["x"], "y": SEED_POINT["y"]}, map_extent=SEED_BBOX, image_display="400,400,96",
        tolerance=5, layers=f"all:{target.layer_id}", extra_params={"sr": 4326})
    results = items(mapping(response, "identify is not an object").get("results"), "identify found no feature")
    names = [mapping(result.get("attributes"), "identify result has no attributes").get("name") for result in results]
    require("alpha" in names, f"identify returned {names}, not the seeded alpha feature")
    return {"names": names}


def _map_tile(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    return {"png_bytes": require_png(client.map_server(target.service_id).tile(0, 0, 0), "map tile is not a PNG")}


def _geometry_metadata(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    metadata = mapping(client.geometry_server().metadata(), "GeometryServer metadata is not an object")
    description = str(metadata.get("serviceDescription", ""))
    require(all(op in description for op in ("buffer", "simplify", "project")), "GeometryServer lacks operations")
    return {"description": description[:80]}


def _geometry_project(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    projected = mapping(client.geometry_server().project(_POINT_GEOMETRIES, in_sr=4326, out_sr=3857),
                        "project is not an object")
    point = mapping(items(projected.get("geometries"), "project returned no geometry")[0], "point")
    require(
        abs(point["x"] - -13635524.4273) < _PROJECT_TOLERANCE
        and abs(point["y"] - 4538539.1534) < _PROJECT_TOLERANCE,
        f"projected alpha point {point} differs from EPSG:3857",
    )
    return {"x": point["x"], "y": point["y"]}


def _geometry_buffer(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    buffered = mapping(client.geometry_server().buffer(_POINT_GEOMETRIES, in_sr=4326, distances=[100],
                                                        unit="9001"), "buffer is not an object")
    rings = mapping(items(buffered.get("geometries"), "buffer returned no geometry")[0], "polygon").get("rings")
    vertices = items(rings, "buffer polygon has no rings")[0]
    require(len(vertices) > _MIN_BUFFER_VERTICES, "buffer polygon is degenerate")
    xs = [vertex[0] for vertex in vertices]
    require(min(xs) < SEED_POINT["x"] < max(xs), "buffer polygon does not surround the input point")
    return {"vertex_count": len(vertices)}


def _geometry_simplify(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    bowtie = {"geometryType": "esriGeometryPolygon",
              "geometries": [{"rings": [[[0, 0], [1, 1], [1, 0], [0, 1], [0, 0]]]}]}
    simplified = mapping(client.geometry_server().simplify(bowtie, sr=4326), "simplify is not an object")
    rings = mapping(items(simplified.get("geometries"), "simplify returned no geometry")[0], "polygon").get("rings")
    require(isinstance(rings, list) and len(rings) == _SIMPLIFIED_BOWTIE_RINGS, "simplify did not split the self-intersecting ring")
    return {"ring_count": len(rings)}


def _vector_metadata(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    metadata = client.vector_tiles(target.service_id).metadata()
    require(metadata.name == target.service_id and metadata.tiles, "VectorTileServer metadata names another service")
    return {"tiles": list(metadata.tiles), "max_lod": metadata.max_lod}


def _vector_style(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    style = mapping(client.vector_tiles(target.service_id).style(), "style is not an object")
    require(style.get("version") == _MAPBOX_STYLE_VERSION and style.get("sources") and style.get("layers"), "style is not Mapbox GL v8")
    return {"sources": sorted(style["sources"])}


def _vector_tile(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    from honua_sdk.protocols import VectorTileCoord

    style = mapping(client.vector_tiles(target.service_id).style(), "style is not an object")
    layers = items(style.get("layers"), "style has no layers")
    source_layers = {
        layer["source-layer"]
        for layer in layers
        if isinstance(layer, dict) and isinstance(layer.get("source-layer"), str)
    }
    require(source_layers, "style declares no source-layer names")
    tile = client.vector_tiles(target.service_id).tile(VectorTileCoord(0, 0, 0))
    require(
        any(name.encode("utf-8") in tile.content for name in source_layers),
        f"vector tile does not carry any advertised source-layer ({sorted(source_layers)})",
    )
    return {"bytes": len(tile.content), "content_type": tile.content_type}


def _vector_tilemap(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    from honua_sdk.protocols import VectorTileMapRequest

    tilemap = client.vector_tiles(target.service_id).tilemap(VectorTileMapRequest(0, 0, 0))
    require(tilemap.data == (1,), "tilemap does not report the populated root tile")
    return {"adjusted": tilemap.adjusted}


def _vector_sprite(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    sprite = client.vector_tiles(target.service_id).sprite()
    require(sprite.content_type.startswith("application/json") and sprite.content.startswith(b"{"),
            "sprite index is not JSON")
    return {"bytes": len(sprite.content)}


def _vector_glyphs(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    glyphs = client.vector_tiles(target.service_id).glyphs("Noto Sans Regular", "0-255")
    require(b"Noto Sans Regular" in glyphs.content[:64], "glyph range is not the requested font stack")
    return {"bytes": len(glyphs.content)}


def _web_map(target: ConformanceTarget) -> dict[str, Any]:
    return {
        "mapOptions": {"extent": _EXTENT},
        "operationalLayers": [{"id": "seed", "url": f"{target.base_url}/rest/services/{target.service_id}/MapServer"}],
        "exportOptions": {"outputSize": [400, 300], "dpi": 96},
    }


def _print_templates(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    templates = [template.layout_template for template in client.printing().list_templates()]
    require("MAP_ONLY" in templates, "printing does not offer the MAP_ONLY layout")
    return {"templates": templates}


def _print_task_info(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    info = client.printing().task_info()
    names = [parameter.name for parameter in info.parameters]
    require("Web_Map_as_JSON" in names, "print task does not accept Web_Map_as_JSON")
    return {"task": info.name, "parameters": names}


def _downloaded(client: HonuaClient, result: Any) -> int:
    document = client.printing().download_result(result)
    require(document.content[:4] in {b"%PDF", b"\x89PNG"}, "print output is neither PDF nor PNG")
    return len(document.content)


def _print_export(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    from honua_sdk.protocols import PrintExportOptions

    result = client.printing().export_map(_web_map(target), PrintExportOptions(mode="sync"))
    return {"output_bytes": _downloaded(client, result)}


def _submitted_job(client: HonuaClient, target: ConformanceTarget) -> str:
    submission = client.printing().submit_job(_web_map(target))
    require(submission.job_id, "submitJob returned no job id")
    terminal = client.printing().wait_for_job(submission.job_id)
    require(terminal.job_status == "esriJobSucceeded", f"print job ended {terminal.job_status}")
    return submission.job_id


def _print_submit(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    return {"job_id": _submitted_job(client, target)}


def _print_status(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    job_id = _submitted_job(client, target)
    status = client.printing().job_status(job_id)
    require(status.job_id == job_id and status.job_status == "esriJobSucceeded", "job status differs")
    return {"job_status": status.job_status}


def _print_result(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    job_id = _submitted_job(client, target)
    result = client.printing().job_result(job_id)
    require(result.job_id == job_id, "job result names another job")
    require(str(result.url).lower().endswith((".png", ".pdf")), f"job result does not link a print file: {result.url}")
    return {"url_suffix": str(result.url).rsplit(".", 1)[-1]}


_FS = "/rest/services/{service}/FeatureServer"
_MS = "/rest/services/{service}/MapServer"
_GS = "/rest/services/Utilities/Geometry/GeometryServer"
_VT = "/rest/services/{service}/VectorTileServer"
_PRINT = "/rest/services/Utilities/PrintingTools/GPServer/Export%20Web%20Map%20Task"
CASES: tuple[SurfaceCase, ...] = build_cases("metadata", (
    ("geoservices-featureserver", "metadata", _feature_metadata, "feature_server(...).metadata", _FS),
    ("geoservices-featureserver", "attachments", _feature_attachments,
     "feature_server(...).query_attachments", "/rest/services/cert_relations/FeatureServer/20/queryAttachments"),
    ("geoservices-featureserver", "related-records", _feature_related,
     "feature_server(...).query_related_records", "/rest/services/cert_relations/FeatureServer/21/queryRelatedRecords"),
    ("geoservices-mapserver", "metadata", _map_metadata, "map_server(...).metadata", _MS),
    ("geoservices-mapserver", "layer-metadata", _map_layer_metadata,
     "map_server(...).layer_metadata", _MS + "/{layer}"),
    ("geoservices-mapserver", "identify", _map_identify, "map_server(...).identify", _MS + "/identify"),
    ("geoservices-geometryserver", "metadata", _geometry_metadata, "geometry_server().metadata", _GS),
    ("geoservices-geometryserver", "project", _geometry_project, "geometry_server().project", _GS + "/project"),
    ("geoservices-geometryserver", "buffer", _geometry_buffer, "geometry_server().buffer", _GS + "/buffer"),
    ("geoservices-geometryserver", "simplify", _geometry_simplify, "geometry_server().simplify", _GS + "/simplify"),
    ("geoservices-vectortileserver", "metadata", _vector_metadata, "vector_tiles(...).metadata", _VT),
    ("geoservices-vectortileserver", "style", _vector_style,
     "vector_tiles(...).style", _VT + "/resources/styles/root.json"),
    ("geoservices-vectortileserver", "tilemap", _vector_tilemap,
     "vector_tiles(...).tilemap", _VT + "/tilemap/0/0/0/1/1"),
    ("geoservices-vectortileserver", "sprite", _vector_sprite,
     "vector_tiles(...).sprite", _VT + "/resources/sprites/sprite.json"),
    ("geoservices-printing", "list-templates", _print_templates,
     "printing().list_templates", "/rest/services/Utilities/PrintingTools/GPServer/Get%20Layout%20Templates%20Info%20Task/execute"),
    ("geoservices-printing", "task-info", _print_task_info, "printing().task_info", _PRINT),
    ("geoservices-printing", "submit-job", _print_submit, "printing().submit_job", _PRINT + "/submitJob"),
    ("geoservices-printing", "job-status", _print_status, "printing().job_status", _PRINT + "/jobs"),
)) + build_cases("media", (
    ("geoservices-mapserver", "export", _map_export, "map_server(...).export", _MS + "/export"),
    ("geoservices-mapserver", "tile", _map_tile, "map_server(...).tile", _MS + "/tile/0/0/0"),
    ("geoservices-vectortileserver", "tile", _vector_tile, "vector_tiles(...).tile", _VT + "/tile/0/0/0.pbf"),
    ("geoservices-vectortileserver", "glyphs", _vector_glyphs,
     "vector_tiles(...).glyphs", _VT + "/resources/fonts/Noto%20Sans%20Regular/0-255.pbf"),
    ("geoservices-printing", "export-map", _print_export, "printing().export_map", _PRINT + "/execute"),
    ("geoservices-printing", "job-result", _print_result, "printing().job_result", _PRINT + "/jobs"),
))
