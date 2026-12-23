"""The OGC API, STAC, OData, WFS, WMS and WMTS endpoints of the offline server."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

import httpx

from .layers import LAYERS, Layer, geojson_features
from .routes import Answer, Routes, content, fixed

_PNG = b"\x89PNG\r\n\x1a\nimage"
_GEOTIFF = b"II*\x00coverage"
_WFS = '<wfs:{0} xmlns:wfs="http://www.opengis.net/wfs/2.0"/>'
_COLLECTIONS: dict[str, Layer] = {
    "parcels": LAYERS["parcels", 0],
    "buildings": LAYERS["stations", 0],
    "2": LAYERS["maui-zoning", 2],
}


def _links(name: str) -> dict[str, Any]:
    return {"id": name, "title": name.title(), "description": name, "links": []}


def _page(request: httpx.Request, features: list[dict[str, Any]], limit: int) -> httpx.Response:
    start = int(request.url.params.get("offset") or 0)
    shown = features[start : start + limit]
    return httpx.Response(
        200,
        json={
            "type": "FeatureCollection",
            "features": shown,
            "links": [],
            "numberMatched": len(features),
            "numberReturned": len(shown),
        },
        headers={"content-type": "application/geo+json"},
    )


def _in_collection(respond: Callable[[httpx.Request, Layer], httpx.Response]) -> Answer:
    def answer(request: httpx.Request, match: re.Match[str]) -> httpx.Response:
        layer = _COLLECTIONS.get(match["collection"])
        return httpx.Response(404) if layer is None else respond(request, layer)

    return answer


def _items(request: httpx.Request, layer: Layer) -> httpx.Response:
    if unknown := layer.refused_fields([name for name in request.url.params.get("properties", "").split(",") if name]):
        return httpx.Response(400, json={"detail": f"Unknown properties: {', '.join(unknown)}"})
    return _page(request, geojson_features(layer), int(request.url.params.get("limit", 10)))


_COLLECTION = r"(?P<collection>[\w-]+)"
_COLLECTION_LIST = {"collections": [_links(name) for name in _COLLECTIONS], "links": []}
_TILESETS = {"tilesets": [{"title": "Parcels", "tileMatrixSetId": "WebMercatorQuad", "dataType": "map", "links": []}]}
ogc_api = Routes(
    {
        "GET /ogc/features": fixed(_links("features")),
        "GET /ogc/features/collections": fixed(_COLLECTION_LIST),
        f"GET /ogc/features/collections/{_COLLECTION}/queryables": _in_collection(
            lambda _request, layer: httpx.Response(200, json={"type": "object", "properties": {name: {} for name in layer.values}})
        ),
        f"GET /ogc/features/collections/{_COLLECTION}/items": _in_collection(_items),
        f"GET /ogc/features/collections/{_COLLECTION}/items/123": _in_collection(
            lambda _request, layer: httpx.Response(200, json=geojson_features(layer)[0])
        ),
        "GET /ogc/maps": fixed(_links("maps")),
        "GET /ogc/maps/openapi.json": fixed({"openapi": "3.0.3", "paths": {}}),
        f"GET /ogc/maps/collections/{_COLLECTION}/map": content(_PNG, "image/png"),
        f"GET /ogc/maps/collections/{_COLLECTION}/map/tiles": fixed(_TILESETS),
        "GET /ogc/tiles/collections": fixed(_COLLECTION_LIST),
        "GET /ogc/tiles/tileMatrixSets": fixed({"tileMatrixSets": [{"id": "WebMercatorQuad", "links": []}]}),
        f"GET /ogc/tiles/collections/{_COLLECTION}/tiles": fixed(_TILESETS),
        f"GET /ogc/tiles/collections/{_COLLECTION}/tiles/WebMercatorQuad/0/0/0": content(_PNG, "image/png"),
        "GET /ogc/coverages/collections": fixed({"collections": [_links("elevation"), _links("1")], "links": []}),
        "GET /ogc/coverages/collections/elevation": fixed(_links("elevation")),
        "GET /ogc/coverages/collections/elevation/coverage": lambda request, _match: (
            httpx.Response(200, content=_GEOTIFF, headers={"content-type": "image/tiff; application=geotiff"})
            if "tif" in request.url.params.get("f", "")
            else httpx.Response(200, json={"type": "Coverage", "domain": {}, "ranges": {}})
        ),
    }
)

_SCENE = {
    "type": "Feature",
    "stac_version": "1.0.0",
    "id": "scene-001",
    "collection": "imagery",
    "geometry": {"type": "Point", "coordinates": [-157.8, 21.3]},
    "bbox": [-157.8, 21.3, -157.8, 21.3],
    "properties": {"datetime": "2026-05-01T00:00:00Z"},
    "assets": {},
    "links": [],
}
_IMAGERY = {**_links("imagery"), "type": "Collection", "stac_version": "1.0.0", "license": "proprietary", "extent": {}}


def _scenes(request: httpx.Request, _match: re.Match[str]) -> httpx.Response:
    return _page(request, [_SCENE], int(request.url.params.get("limit", 10)))


stac = Routes(
    {
        "GET /stac": fixed({**_links("catalog"), "type": "Catalog", "stac_version": "1.0.0"}),
        "GET /stac/collections": fixed({"collections": [_IMAGERY], "links": []}),
        "GET /stac/collections/imagery": fixed(_IMAGERY),
        "GET /stac/collections/imagery/items": _scenes,
        "GET /stac/collections/imagery/items/scene-001": fixed(_SCENE),
        "(?:GET|POST) /stac/search": _scenes,
    }
)


def _odata_rows(columns: tuple[str, ...]) -> Answer:
    rows = [{"Id": number, "ObjectId": number, "Name": f"Row {number}", "Status": "active"} for number in range(3)]

    def answer(request: httpx.Request, _match: re.Match[str]) -> httpx.Response:
        shown = [name for name in request.url.params.get("$select", ",".join(columns)).split(",") if name]
        if unknown := set(shown) - set(columns):
            return httpx.Response(400, json={"error": {"code": "400", "message": f"Unknown columns: {sorted(unknown)}"}})
        start = int(request.url.params.get("$skip") or 0)
        page = rows[start : start + int(request.url.params.get("$top") or len(rows))]
        return httpx.Response(200, json={"@odata.count": len(rows), "value": [{name: row[name] for name in shown} for row in page]})

    return answer


odata = Routes(
    {
        "GET /odata/?": fixed({"@odata.context": "$metadata", "value": [{"name": "Layers", "url": "Layers"}]}),
        r"GET /odata/\$metadata": content('<edmx:Edmx xmlns:edmx="http://docs.oasis-open.org/odata/ns/edmx"/>', "application/xml"),
        "GET /odata/Layers": _odata_rows(("Id", "Name")),
        r"GET /odata/Layers\(0\)": fixed({"Id": 0, "Name": "Parcels"}),
        r"GET /odata/Layers\(\d+\)/Features": _odata_rows(("ObjectId", "Name", "Status")),
        r"GET /odata/Features\(LayerId=0,ObjectId=123\)": fixed({"ObjectId": 123, "Name": "Parcel A"}),
    }
)


def _by_operation(contents: dict[str, tuple[bytes | str, str]]) -> Answer:
    """Answer by the ``request`` parameter that the older OGC services use instead of a path."""

    def answer(request: httpx.Request, match: re.Match[str]) -> httpx.Response:
        operation = {name.casefold(): value for name, value in request.url.params.items()}.get("request", "Transaction")
        if operation not in contents:
            return httpx.Response(404)
        body, media_type = contents[operation]
        return content(body, media_type, etag='"v1"', cache_control="max-age=60")(request, match)

    return answer


_XML = "application/xml"
ogc_services = Routes(
    {
        "(?:GET|POST) /wfs": _by_operation(
            {
                "GetCapabilities": (_WFS.format("WFS_Capabilities"), _XML),
                "DescribeFeatureType": ('<xsd:schema xmlns:xsd="http://www.w3.org/2001/XMLSchema"/>', _XML),
                "GetFeature": (_WFS.format("FeatureCollection"), _XML),
                "Transaction": (_WFS.format("TransactionResponse"), _XML),
            }
        ),
        "GET /ogc/services/basemap/wms": _by_operation(
            {
                "GetCapabilities": ('<WMS_Capabilities version="1.3.0"/>', _XML),
                "GetMap": (_PNG, "image/png"),
                "GetFeatureInfo": ("objectid = 1", "text/plain"),
            }
        ),
        "GET /ogc/services/basemap/wmts": _by_operation(
            {"GetCapabilities": ('<Capabilities version="1.0.0"/>', _XML), "GetTile": (_PNG, "image/png")}
        ),
    }
)
