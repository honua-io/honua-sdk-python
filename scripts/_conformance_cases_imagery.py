"""ImageServer, managed COG, Zarr datacube, and PMTiles cases."""
from __future__ import annotations

import os
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

import httpx

from scripts._conformance_surfaces import build_cases, SEED_BBOX, SEED_POINT, SurfaceCase, mapping, require, require_png

if TYPE_CHECKING:
    from honua_sdk import HonuaClient
    from scripts._conformance import ConformanceTarget, FixtureBundle

_IMAGE_SERVICE = "browser_compat"
_COG_ARTIFACT = "/api/v1/rasters/cog/cog/0/1.tif"
# The seeded Web Mercator COG covers WebMercatorQuad z=16 x=10482..10483 y=25332..25333.
_COG_TILE = (16, 10482, 25332)
_ZARR_EXTENT = (-122.5, 37.7, -122.34, 37.86)
_TILE_MATRIX_SETS = {3857: "WebMercatorQuad", 4326: "WorldCRS84Quad"}
_PMTILES = "/api/v1/tiles/pmtiles/pmtiles/test_service/0/WebMercatorQuad.pmtiles"

_ARTIFACT_SRID = 4326
_HTTP_OK = 200
_PMTILES_SPEC_VERSION = 3


def _seeded_id(name: str) -> int:
    value = os.environ.get(name)
    require(value and value.isdigit(), f"{name} is not set; the conformance seed registers it")
    return int(str(value))


def _image_metadata(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    metadata = mapping(client.image_server(_IMAGE_SERVICE).metadata(), "ImageServer metadata is not an object")
    require(metadata.get("extent") and metadata.get("bandCount", 1) >= 1, "ImageServer metadata lacks an extent")
    return {"name": metadata.get("name"), "pixel_type": metadata.get("pixelType")}


def _image_export(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    image = client.image_server(_IMAGE_SERVICE).export_image(SEED_BBOX, size=(400, 400))
    return {"png_bytes": require_png(image, "exportImage is not a PNG")}


def _image_identify(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    result = mapping(client.image_server(_IMAGE_SERVICE).identify(SEED_POINT), "identify is not an object")
    location = mapping(result.get("location"), "identify has no location")
    require((location.get("x"), location.get("y")) == (SEED_POINT["x"], SEED_POINT["y"]), "identify moved the point")
    return {"value": result.get("value")}


def _image_query(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    result = mapping(client.image_server(_IMAGE_SERVICE).query(extra_params={"where": "1=1"}), "query not an object")
    require(result.get("geometryType") == "esriGeometryPolygon" and result.get("features"), "no raster catalog items")
    return {"feature_count": len(result["features"])}


def _image_tile(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    return {"png_bytes": require_png(client.image_server(_IMAGE_SERVICE).tile(0, 0, 0), "image tile is not a PNG")}


def _cog_open_url(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    metadata = client.cog().open_url(f"{target.base_url.rstrip('/')}{_COG_ARTIFACT}").inspect()
    require(metadata.srid == _ARTIFACT_SRID and metadata.tile_width > 0 and metadata.overviews, "COG artifact is not tiled")
    return {"width": metadata.width, "height": metadata.height, "compression": metadata.compression}


def _cog_check_support(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    metadata = client.cog().open_url(f"{target.base_url.rstrip('/')}{_COG_ARTIFACT}").inspect()
    evaluation = client.cog().check_support(metadata)
    require(not evaluation.is_supported and evaluation.code == "COG_UNSUPPORTED_CRS",
            f"EPSG:4326 artifact evaluated as {evaluation.code}; the server refuses it for direct serving")
    return {"code": evaluation.code, "promotion_process_id": evaluation.promotion_process_id}


def _cog_tile(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    from honua_sdk.cog import CogTileRequest

    tile = client.cog().tile(_seeded_id("HONUA_CERT_COG_ID"), CogTileRequest(*_COG_TILE))
    return {"png_bytes": require_png(tile.content, "cloud raster tile is not a PNG")}


def _variable(raw: Mapping[str, Any]) -> Any:
    from honua_sdk.protocols import ZarrVariableMetadata

    return ZarrVariableMetadata(
        str(raw["name"]), tuple(raw["shape"]), tuple(raw["chunks"]), str(raw["dataType"]),
        raw.get("compressor"), tuple(raw["dimensionNames"]),
    )


def _zarr_registration(target: ConformanceTarget) -> Any:
    from honua_sdk.protocols import ZarrStoreRegistration

    store_id = _seeded_id("HONUA_CERT_ZARR_STORE_ID")
    response = httpx.get(f"{target.base_url.rstrip('/')}/api/v1/admin/zarr-stores/{store_id}",
                         headers={"X-API-Key": str(target.api_key)}, timeout=30)
    response.raise_for_status()
    raw = response.json()
    return ZarrStoreRegistration(
        id=raw["id"], layer_id=raw["layerId"], name=raw["name"], description=raw.get("description"),
        provider=raw["provider"], bucket=raw["bucket"], root_path=raw["rootPath"], zarr_format=raw.get("zarrFormat"),
        srid=raw.get("srid"), variable_count=raw.get("variableCount"), primary_variable=raw.get("primaryVariable"),
        variables=tuple(_variable(item) for item in raw.get("variables") or ()),
        metadata_scanned_at=raw.get("metadataScannedAt"), created_at=raw["createdAt"],
    )


def _zarr_assess(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    from honua_sdk.protocols import ZarrReadinessOptions

    registration = _zarr_registration(target)
    require(registration.srid in _TILE_MATRIX_SETS, f"scanned store srid {registration.srid} is unexpected")
    options = ZarrReadinessOptions(_ZARR_EXTENT, int(registration.srid), variable="temperature")
    assessment = client.zarr().assess(registration, options)
    require(assessment.server_tile_handoff == "ready", f"scanned store is not tile-ready: {assessment.failures}")
    return {"metadata": assessment.metadata, "srid": registration.srid}


def _zarr_tile(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    from honua_sdk.protocols import ZarrTileRequest

    registration = _zarr_registration(target)
    tms = _TILE_MATRIX_SETS[int(registration.srid)]
    tile = client.zarr().tile(ZarrTileRequest(registration.layer_id, tms, 0, 0, 0, variable="temperature"))
    require(tile.status_code == _HTTP_OK, f"datacube tile over the seeded cube answered {tile.status_code}")
    return {"tile_matrix_set": tms, "png_bytes": require_png(tile.content, "datacube tile is not a PNG")}


def _pmtiles_header(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    header = client.pmtiles().header(_PMTILES)
    require(header.spec_version == _PMTILES_SPEC_VERSION and header.max_zoom >= header.min_zoom, "PMTiles header is not v3")
    return {"min_zoom": header.min_zoom, "max_zoom": header.max_zoom}


def _pmtiles_describe(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    archive = client.pmtiles().describe(_PMTILES)
    require(archive.header.spec_version == _PMTILES_SPEC_VERSION and archive.vector_layers, "archive metadata lists no vector layers")
    return {"tile_kind": str(archive.tile_kind), "vector_layers": len(archive.vector_layers)}


def _pmtiles_tile(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    from honua_sdk.protocols import PmtilesTileCoords

    header = client.pmtiles().header(_PMTILES)
    tile = client.pmtiles().tile(_PMTILES, PmtilesTileCoords(header.min_zoom, 0, 0))
    require(tile is not None and tile.content, "PMTiles archive has no root tile")
    assert tile is not None
    return {"bytes": len(tile.content)}


def _pmtiles_tilejson(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    document = client.pmtiles().tilejson(target.layer_id)
    require(document.tilejson.startswith("3.") and document.tiles, "TileJSON is not a 3.x document with tiles")
    return {"tiles": list(document.tiles)}


_IS = f"/rest/services/{_IMAGE_SERVICE}/ImageServer"
CASES: tuple[SurfaceCase, ...] = build_cases("metadata", (
    ("geoservices-imageserver", "metadata", _image_metadata, "image_server(...).metadata", _IS),
    ("geoservices-imageserver", "identify", _image_identify, "image_server(...).identify", _IS + "/identify"),
    ("geoservices-imageserver", "query", _image_query, "image_server(...).query", _IS + "/query"),
    ("cog", "check-support", _cog_check_support, "cog().check_support", _COG_ARTIFACT),
    ("zarr", "assess", _zarr_assess, "zarr().assess", "/api/v1/admin/zarr-stores"),
    ("pmtiles", "describe", _pmtiles_describe, "pmtiles().describe", _PMTILES),
    ("pmtiles", "tilejson", _pmtiles_tilejson, "pmtiles().tilejson", "/tiles/{layer}/tile.json"),
)) + build_cases("media", (
    ("geoservices-imageserver", "export-image", _image_export, "image_server(...).export_image", _IS + "/exportImage"),
    ("geoservices-imageserver", "tile", _image_tile, "image_server(...).tile", _IS + "/tile/0/0/0"),
    ("cog", "open-url", _cog_open_url, "cog().open_url", _COG_ARTIFACT),
    ("cog", "tile", _cog_tile, "cog().tile", "/api/v1/cloud-rasters"),
    ("zarr", "tile", _zarr_tile, "zarr().tile", "/api/v1/datacubes/2000/tiles"),
    ("pmtiles", "header", _pmtiles_header, "pmtiles().header", _PMTILES),
    ("pmtiles", "tile", _pmtiles_tile, "pmtiles().tile", _PMTILES),
))
