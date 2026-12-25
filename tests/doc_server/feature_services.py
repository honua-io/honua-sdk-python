"""The service catalog and the FeatureServer endpoints of the offline server."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import parse_qs

import httpx
from shapely.geometry import Point, Polygon, mapping

from .layers import LAYERS, SQUARES, Layer, arrow_stream, parquet_file
from .routes import Answer, Routes, fixed

_COLUMNAR = {
    "arrow": (arrow_stream, "application/vnd.apache.arrow.stream"),
    "parquet": (parquet_file, "application/vnd.apache.parquet"),
}
_WGS84 = 4326
_GEOMETRY_TYPES = {"Polygon": "esriGeometryPolygon", "Point": "esriGeometryPoint"}


def _parameters(request: httpx.Request) -> dict[str, Any]:
    if request.headers.get("content-type", "").startswith("application/json"):
        return dict(json.loads(request.content))
    body = {name: values[0] for name, values in parse_qs(request.content.decode()).items()}
    return {**dict(request.url.params), **body}


def _refusal(message: str) -> httpx.Response:
    return httpx.Response(200, json={"error": {"code": 400, "message": message, "details": []}})


def _spatial_reference(parameters: dict[str, str]) -> int:
    return int(parameters.get("outSR") or _WGS84)


def _query(request: httpx.Request, layer: Layer) -> httpx.Response:
    parameters = _parameters(request)
    requested = [name.strip() for name in parameters.get("outFields", "*").split(",") if name.strip()]
    if unknown := layer.refused_fields(requested):
        return _refusal(f"Unknown outFields: {', '.join(unknown)}")
    if parameters.get("returnCountOnly") == "true":
        return httpx.Response(200, json={"count": len(SQUARES)})
    if parameters.get("returnIdsOnly") == "true":
        object_ids = [row[layer.object_id_field] for row in layer.attributes()]
        return httpx.Response(200, json={"objectIdFieldName": layer.object_id_field, "objectIds": object_ids})
    if "outStatistics" in parameters:
        return _statistics(parameters)
    srid = _spatial_reference(parameters)
    if parameters.get("f") in _COLUMNAR:
        first_page = int(parameters.get("resultOffset") or 0) == 0
        encode, media_type = _COLUMNAR[parameters["f"]]
        table = encode(layer, srid, rows=len(SQUARES) if first_page else 0)
        return httpx.Response(200, content=table, headers={"content-type": media_type})
    return httpx.Response(200, json=_json_page(layer, parameters, requested))


def _statistics(parameters: dict[str, str]) -> httpx.Response:
    names = [statistic["outStatisticFieldName"] for statistic in json.loads(parameters["outStatistics"])]
    group = parameters.get("groupByFieldsForStatistics")
    attributes: dict[str, Any] = {**({group: "R1"} if group else {}), **dict.fromkeys(names, 2700.5)}
    return httpx.Response(200, json={"features": [{"attributes": attributes}], "exceededTransferLimit": False})


def _coordinates(geometry: Point | Polygon) -> dict[str, Any]:
    if isinstance(geometry, Point):
        return {"x": geometry.x, "y": geometry.y}
    return {"rings": mapping(geometry)["coordinates"]}


def _json_page(layer: Layer, parameters: dict[str, str], requested: list[str]) -> dict[str, Any]:
    start = int(parameters.get("resultOffset") or 0)
    stop = start + int(parameters.get("resultRecordCount") or len(SQUARES))
    shown = {name.casefold() for name in requested}
    features: list[dict[str, Any]] = []
    for row, geometry in zip(layer.attributes()[start:stop], layer.geometries[start:stop], strict=True):
        kept = {name: value for name, value in row.items() if "*" in shown or name.casefold() in shown}
        feature: dict[str, Any] = {"attributes": kept}
        if parameters.get("returnGeometry", "true") == "true":
            feature["geometry"] = _coordinates(geometry)
        features.append(feature)
    return {
        "objectIdFieldName": layer.object_id_field,
        "geometryType": _GEOMETRY_TYPES[layer.geometries[0].geom_type],
        "spatialReference": {"wkid": _spatial_reference(parameters)},
        "fields": layer.fields(),
        "features": features,
        "exceededTransferLimit": stop < len(SQUARES),
    }


def _apply_edits(request: httpx.Request, layer: Layer) -> httpx.Response:
    parameters = _parameters(request)
    adds, updates = (parameters.get(name, []) for name in ("adds", "updates"))
    for feature in [*adds, *updates]:
        if unknown := layer.refused_fields(list(feature.get("attributes", {}))):
            return _refusal(f"Unknown fields: {', '.join(unknown)}")
    deletes = [int(object_id) for object_id in parameters.get("deletes", [])]
    changed = [feature["attributes"][name] for feature in updates for name in feature["attributes"] if name.casefold() == layer.object_id_field.casefold()]
    return httpx.Response(
        200,
        json={
            "addResults": [{"objectId": 100 + index, "success": True} for index in range(len(adds))],
            "updateResults": [{"objectId": object_id, "success": True} for object_id in changed],
            "deleteResults": [{"objectId": object_id, "success": True} for object_id in deletes],
        },
    )


def _describe_layer(layer_id: int, name: str, layer: Layer) -> dict[str, Any]:
    return {
        "id": layer_id,
        "name": name,
        "type": "Feature Layer",
        "geometryType": _GEOMETRY_TYPES[layer.geometries[0].geom_type],
        "objectIdField": layer.object_id_field,
        "fields": layer.fields(),
        "maxRecordCount": 2000,
        "capabilities": "Query,Create,Update,Delete",
        "supportedQueryFormats": "JSON, geoJSON, arrow, parquet",
        "supportsPagination": True,
        "advancedQueryCapabilities": {"supportsPagination": True, "supportsStatistics": True, "supportsDistinct": True},
        "extent": {"xmin": -156.5, "ymin": 20.8, "xmax": -156.22, "ymax": 20.88, "spatialReference": {"wkid": _WGS84}},
    }


def _layer_answer(respond: Any) -> Answer:
    def answer(request: httpx.Request, match: re.Match[str]) -> httpx.Response:
        layer = LAYERS.get((match["service"], int(match["layer"])))
        return httpx.Response(404) if layer is None else respond(request, layer, match)

    return answer


def _describe_service(_request: httpx.Request, match: re.Match[str]) -> httpx.Response:
    layers = [{"id": layer_id, "name": f"{name} {layer_id}"} for name, layer_id in LAYERS if name == match["service"]]
    if not layers:
        return httpx.Response(404)
    return httpx.Response(200, json={"currentVersion": 11.0, "layers": layers, "tables": [], "maxRecordCount": 2000})


_SERVICES = [{"name": name, "type": "FeatureServer"} for name in dict.fromkeys(name for name, _ in LAYERS)]
_FOLDER = "Survey"


def _catalog(folder: str) -> dict[str, Any]:
    services = [service for service in _SERVICES if service["name"].rpartition("/")[0] == folder]
    return {"currentVersion": 11.0, "folders": [] if folder else [_FOLDER], "services": services}


_FEATURE_SERVER = r"/rest/services/(?P<service>[\w/-]+)/FeatureServer"
feature_services = Routes(
    {
        "GET /healthz/ready": fixed({"status": "Healthy"}),
        "GET /rest/services": fixed(_catalog("")),
        f"GET /rest/services/{_FOLDER}": fixed(_catalog(_FOLDER)),
        f"GET {_FEATURE_SERVER}": _describe_service,
        rf"GET {_FEATURE_SERVER}/(?P<layer>\d+)": _layer_answer(
            lambda _request, layer, match: httpx.Response(200, json=_describe_layer(int(match["layer"]), match["service"], layer))
        ),
        rf"(?:GET|POST) {_FEATURE_SERVER}/(?P<layer>\d+)/query": _layer_answer(lambda request, layer, _match: _query(request, layer)),
        rf"POST {_FEATURE_SERVER}/(?P<layer>\d+)/applyEdits": _layer_answer(
            lambda request, layer, _match: _apply_edits(request, layer)
        ),
    }
)
