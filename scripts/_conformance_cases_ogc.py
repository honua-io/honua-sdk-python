"""OGC API (Features, Maps, Tiles, Coverages, Records, Processes) and STAC read cases."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from scripts._conformance_surfaces import SEED_BBOX, SurfaceCase, items, mapping, require, require_png

if TYPE_CHECKING:
    from honua_sdk import HonuaClient
    from scripts._conformance import ConformanceTarget, FixtureBundle

_TEST_COLLECTION = "0"
_RECORDS_COLLECTION = "honua-catalog"
_PROCESS_ID = "honua-geoprocessing"


def _landing(document: object, surface: str) -> dict[str, Any]:
    landing = mapping(document, f"{surface} landing page is not an object")
    links = items(landing.get("links"), f"{surface} landing page has no links")
    rels = {link.get("rel") for link in links if isinstance(link, dict)}
    require({"self", "conformance"} <= rels, f"{surface} landing page lacks self/conformance links")
    return {"title": landing.get("title"), "link_rels": sorted(str(rel) for rel in rels if rel)}


def _conformance(document: object, surface: str, marker: str) -> dict[str, Any]:
    classes = items(mapping(document, f"{surface} conformance is not an object").get("conformsTo"),
                    f"{surface} conformance lists no classes")
    require(any(marker in str(uri) for uri in classes), f"{surface} conformance does not declare {marker}")
    return {"class_count": len(classes)}


def _collection_ids(document: object, surface: str) -> list[str]:
    collections = items(mapping(document, f"{surface} collections is not an object").get("collections"),
                        f"{surface} lists no collections")
    return [str(entry.get("id")) for entry in collections if isinstance(entry, dict)]


def _features_landing(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    return _landing(client.ogc_features().landing(), "OGC API Features")


def _features_conformance(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    return _conformance(client.ogc_features().conformance(), "OGC API Features", "ogcapi-features-1/1.0/conf/core")


def _features_collections(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    ids = _collection_ids(client.ogc_features().collections(), "OGC API Features")
    require(_TEST_COLLECTION in ids, "OGC API Features does not list the seeded test layer collection")
    return {"collection_ids": ids}


def _features_item(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    feature = mapping(client.ogc_features().item(_TEST_COLLECTION, 1), "OGC item is not an object")
    require(feature.get("type") == "Feature", "OGC item is not a GeoJSON Feature")
    geometry = mapping(feature.get("geometry"), "OGC item has no geometry")
    require(geometry.get("coordinates") == [-122.49, 37.71], "OGC item 1 is not the seeded alpha point")
    properties = mapping(feature.get("properties"), "OGC item has no properties")
    require(properties.get("name") == "alpha", "OGC item 1 is not the seeded alpha feature")
    return {"id": feature.get("id"), "name": properties.get("name")}


def _maps_landing(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    landing = mapping(client.ogc_maps().landing(), "OGC API Maps landing page is not an object")
    require(isinstance(landing.get("links"), list) and landing["links"], "OGC API Maps landing has no links")
    return {"title": landing.get("title")}


def _maps_conformance(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    return _conformance(client.ogc_maps().conformance(), "OGC API Maps", "ogcapi-maps-1")


def _maps_collection_map(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    image = client.ogc_maps().collection_map(_TEST_COLLECTION, bbox=SEED_BBOX)
    return {"png_bytes": require_png(image, "OGC API Maps collection map is not a PNG")}


def _tiles_landing(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    return _landing(client.ogc_tiles().landing(), "OGC API Tiles")


def _tiles_conformance(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    return _conformance(client.ogc_tiles().conformance(), "OGC API Tiles", "ogcapi-tiles-1")


def _tiles_collections(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    ids = _collection_ids(client.ogc_tiles().collections(), "OGC API Tiles")
    require(_TEST_COLLECTION in ids, "OGC API Tiles does not list the seeded test layer")
    return {"collection_ids": ids}


def _tiles_matrix_sets(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    sets = items(mapping(client.ogc_tiles().tile_matrix_sets(), "tile matrix sets is not an object")
                 .get("tileMatrixSets"), "no tile matrix sets advertised")
    ids = [str(entry.get("id")) for entry in sets if isinstance(entry, dict)]
    require("WebMercatorQuad" in ids, "WebMercatorQuad is not advertised")
    return {"tile_matrix_sets": ids}


def _tiles_tile(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    tile = client.ogc_tiles().tile("WebMercatorQuad", "0", 0, 0, collection_id=_TEST_COLLECTION)
    require(isinstance(tile, (bytes, bytearray)) and b"layer" in tile, "OGC tile is not a Mapbox vector tile")
    return {"tile_bytes": len(tile)}


def _coverages_landing(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    return _landing(client.ogc_coverages().landing(), "OGC API Coverages")


def _coverages_conformance(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    return _conformance(client.ogc_coverages().conformance(), "OGC API Coverages", "ogcapi-coverages-1")


def _coverages_collections(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    ids = _collection_ids(client.ogc_coverages().collections(), "OGC API Coverages")
    require(_TEST_COLLECTION in ids, "OGC API Coverages does not list the seeded raster layer")
    return {"collection_ids": ids}


def _coverages_get(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    from honua_sdk.protocols import CoverageRequest

    result = client.ogc_coverages().get_coverage(_TEST_COLLECTION, CoverageRequest(allow_full_coverage=True))
    require(result.content[:4] in {b"II*\x00", b"MM\x00*"}, "coverage is not a GeoTIFF")
    return {"content_type": result.content_type, "bytes": len(result.content)}


def _records_landing(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    return _landing(client.ogc_records().landing(), "OGC API Records")


def _records_conformance(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    return _conformance(client.ogc_records().conformance(), "OGC API Records", "ogcapi-records-1")


def _records_collections(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    ids = _collection_ids(client.ogc_records().collections(), "OGC API Records")
    require(_RECORDS_COLLECTION in ids, "OGC API Records does not list the catalog collection")
    return {"collection_ids": ids}


def _record_titles(document: object) -> list[str]:
    records = items(mapping(document, "records response is not an object").get("features"), "no catalog records")
    return [str(mapping(record.get("properties"), "record has no properties").get("title")) for record in records]


def _records_items(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    titles = _record_titles(client.ogc_records().items(_RECORDS_COLLECTION))
    require("test_service" in titles, "catalog records do not include the seeded test_service")
    return {"record_count": len(titles)}


def _records_search(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    titles = _record_titles(client.ogc_records().search(collection_id=_RECORDS_COLLECTION, params={"q": "browser"}))
    require(titles and all("browser" in title.lower() for title in titles), "records search did not filter by q")
    return {"matched_titles": titles}


def _processes_landing(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    return _landing(client.ogc_processes().landing(), "OGC API Processes")


def _processes_conformance(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    return _conformance(client.ogc_processes().conformance(), "OGC API Processes", "ogcapi-processes-1")


def _processes_process(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    process = mapping(client.ogc_processes().process(_PROCESS_ID), "process description is not an object")
    require(process.get("id") == _PROCESS_ID, "process description names another process")
    require(isinstance(process.get("inputs"), dict) and process["inputs"], "process description has no inputs")
    return {"inputs": sorted(process["inputs"])}


def _stac_catalog(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    catalog = mapping(client.stac().catalog(), "STAC catalog is not an object")
    require(catalog.get("type") == "Catalog" and catalog.get("stac_version"), "STAC root is not a Catalog")
    return {"id": catalog.get("id"), "stac_version": catalog.get("stac_version")}


def _stac_collections(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    ids = _collection_ids(client.stac().collections(), "STAC")
    require(_TEST_COLLECTION in ids, "STAC does not list the seeded test layer collection")
    return {"collection_ids": ids}


def _stac_collection(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    collection = mapping(client.stac().collection(_TEST_COLLECTION), "STAC collection is not an object")
    require(collection.get("type") == "Collection" and collection.get("id") == _TEST_COLLECTION,
            "STAC collection is not the seeded test layer")
    return {"title": collection.get("title")}


def _stac_feature_ids(document: object) -> list[str]:
    features = items(mapping(document, "STAC item collection is not an object").get("features"), "no STAC items")
    return [str(feature.get("id")) for feature in features if isinstance(feature, dict)]


def _stac_items(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    ids = _stac_feature_ids(client.stac().items(_TEST_COLLECTION))
    require("1" in ids, "STAC items do not include seeded feature 1")
    return {"item_ids": ids}


def _stac_item(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    item = mapping(client.stac().item(_TEST_COLLECTION, "1"), "STAC item is not an object")
    require(item.get("type") == "Feature" and item.get("id") == "1", "STAC item is not seeded feature 1")
    require(item.get("bbox") == [-122.49, 37.71, -122.49, 37.71], "STAC item bbox differs from the seeded point")
    return {"collection": item.get("collection")}


def _stac_search(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    ids = _stac_feature_ids(client.stac().search(
        params={"collections": _TEST_COLLECTION, "bbox": "-122.5,37.7,-122.48,37.715"}))
    require(ids == ["1"], f"STAC bbox search returned {ids}, not only the seeded alpha item")
    return {"item_ids": ids}


def _case(surface: str, operation: str, runner: Any, sdk_method: str, path: str, fixture: str) -> SurfaceCase:
    facets = ("positive", "metadata") if fixture == "feature_describe_service" else ("positive", "media-schema")
    name = f"{surface}_{operation}".replace("-", "_")
    return SurfaceCase(name, surface, operation, facets, fixture, sdk_method, path, runner)


_META = "feature_describe_service"
_QUERY = "feature_query"
_TILE = "tile_get_tile"
CASES: tuple[SurfaceCase, ...] = (
    _case("ogc-api-features", "landing", _features_landing, "ogc_features().landing", "/ogc/features", _META),
    _case("ogc-api-features", "conformance", _features_conformance, "ogc_features().conformance",
          "/ogc/features/conformance", _META),
    _case("ogc-api-features", "collections", _features_collections, "ogc_features().collections",
          "/ogc/features/collections", _META),
    _case("ogc-api-features", "item", _features_item, "ogc_features().item",
          "/ogc/features/collections/{layer}/items/1", _QUERY),
    _case("ogc-api-maps", "landing", _maps_landing, "ogc_maps().landing", "/ogc/maps", _META),
    _case("ogc-api-maps", "conformance", _maps_conformance, "ogc_maps().conformance", "/ogc/maps/conformance", _META),
    _case("ogc-api-maps", "collection-map", _maps_collection_map, "ogc_maps().collection_map",
          "/ogc/maps/collections/{layer}/map", _TILE),
    _case("ogc-api-tiles", "landing", _tiles_landing, "ogc_tiles().landing", "/ogc/tiles", _META),
    _case("ogc-api-tiles", "conformance", _tiles_conformance, "ogc_tiles().conformance", "/ogc/tiles/conformance", _META),
    _case("ogc-api-tiles", "collections", _tiles_collections, "ogc_tiles().collections",
          "/ogc/tiles/collections", _META),
    _case("ogc-api-tiles", "tile-matrix-sets", _tiles_matrix_sets, "ogc_tiles().tile_matrix_sets",
          "/ogc/tiles/tileMatrixSets", _META),
    _case("ogc-api-tiles", "tile", _tiles_tile, "ogc_tiles().tile",
          "/ogc/tiles/collections/{layer}/tiles/WebMercatorQuad/0/0/0", _TILE),
    _case("ogc-api-coverages", "landing", _coverages_landing, "ogc_coverages().landing", "/ogc/coverages", _META),
    _case("ogc-api-coverages", "conformance", _coverages_conformance, "ogc_coverages().conformance",
          "/ogc/coverages/conformance", _META),
    _case("ogc-api-coverages", "collections", _coverages_collections, "ogc_coverages().collections",
          "/ogc/coverages/collections", _META),
    _case("ogc-api-coverages", "get-coverage", _coverages_get, "ogc_coverages().get_coverage",
          "/ogc/coverages/collections/{layer}/coverage", _TILE),
    _case("ogc-api-records", "landing", _records_landing, "ogc_records().landing", "/ogc/records", _META),
    _case("ogc-api-records", "conformance", _records_conformance, "ogc_records().conformance",
          "/ogc/records/conformance", _META),
    _case("ogc-api-records", "collections", _records_collections, "ogc_records().collections",
          "/ogc/records/collections", _META),
    _case("ogc-api-records", "items", _records_items, "ogc_records().items",
          "/ogc/records/collections/honua-catalog/items", _QUERY),
    _case("ogc-api-records", "search", _records_search, "ogc_records().search",
          "/ogc/records/collections/honua-catalog/items", _QUERY),
    _case("ogc-api-processes", "landing", _processes_landing, "ogc_processes().landing", "/ogc/processes", _META),
    _case("ogc-api-processes", "conformance", _processes_conformance, "ogc_processes().conformance",
          "/ogc/processes/conformance", _META),
    _case("ogc-api-processes", "process", _processes_process, "ogc_processes().process",
          "/ogc/processes/processes/honua-geoprocessing", _META),
    _case("stac", "catalog", _stac_catalog, "stac().catalog", "/stac", _META),
    _case("stac", "collections", _stac_collections, "stac().collections", "/stac/collections", _META),
    _case("stac", "collection", _stac_collection, "stac().collection", "/stac/collections/{layer}", _META),
    _case("stac", "items", _stac_items, "stac().items", "/stac/collections/{layer}/items", _QUERY),
    _case("stac", "item", _stac_item, "stac().item", "/stac/collections/{layer}/items/1", _QUERY),
    _case("stac", "search", _stac_search, "stac().search", "/stac/search", _QUERY),
)
