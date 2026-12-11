"""OGC web services (WMS, WFS, WCS, WMTS) and OData read cases."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from scripts._conformance_surfaces import SEED_BBOX, SurfaceCase, items, mapping, require, require_png

if TYPE_CHECKING:
    from honua_sdk import HonuaClient
    from scripts._conformance import ConformanceTarget, FixtureBundle

_RASTER_SERVICE = "browser_compat"
_RASTER_COVERAGE = "coverage_2000"
_WMS_LAYER = "0"
_ALPHA_BBOX = (37.705, -122.495, 37.715, -122.485)


def _xml_text(document: object, root_tag: str, surface: str) -> str:
    text = document.decode("utf-8") if isinstance(document, (bytes, bytearray)) else document
    require(isinstance(text, str) and root_tag in text, f"{surface} response is not a {root_tag} document")
    assert isinstance(text, str)
    return text


def _wms_capabilities(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    text = _xml_text(client.wms(target.service_id).capabilities(), "WMS_Capabilities", "WMS")
    require("<Name>0</Name>" in text, "WMS capabilities do not list the seeded layer")
    return {"version_1_3_0": 'version="1.3.0"' in text}


def _wms_map(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    image = client.wms(target.service_id).map(layers=_WMS_LAYER, bbox=SEED_BBOX, width=64, height=64)
    return {"png_bytes": require_png(image, "WMS GetMap did not return a PNG")}


def _wms_feature_info(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    info = client.wms(target.service_id).feature_info(
        layers=_WMS_LAYER, query_layers=_WMS_LAYER, i=50, j=50, bbox=_ALPHA_BBOX, width=101, height=101)
    collection = mapping(info, "WMS GetFeatureInfo did not return GeoJSON")
    features = items(collection.get("features"), "WMS GetFeatureInfo found no feature at the alpha point")
    names = [mapping(feature.get("properties"), "feature has no properties").get("name") for feature in features]
    require("alpha" in names, f"WMS GetFeatureInfo returned {names}, not the seeded alpha feature")
    return {"names": names}


def _wfs_type_names(client: HonuaClient) -> list[str]:
    text = _xml_text(client.wfs().capabilities(), "WFS_Capabilities", "WFS")
    return re.findall(r"<(?:wfs:)?Name>([^<]+)</(?:wfs:)?Name>", text)


def _wfs_test_type(client: HonuaClient) -> str:
    names = [name for name in _wfs_type_names(client)
             if "test" in name.lower() and not {"scratch", "insert"} & set(re.split(r"\W+", name.lower()))]
    require(names, "WFS capabilities do not list the seeded test feature type")
    return names[0]


def _wfs_capabilities(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    return {"feature_type": _wfs_test_type(client), "type_count": len(_wfs_type_names(client))}


def _wfs_describe(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    text = _xml_text(client.wfs().describe_feature_type(_wfs_test_type(client)), "schema", "WFS DescribeFeatureType")
    require('name="name"' in text, "WFS schema does not describe the seeded name field")
    return {"schema_bytes": len(text)}


def _wfs_get_feature(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    result = client.wfs().get_feature(type_names=_wfs_test_type(client), extra_params={"count": 5,
                                                                         "outputFormat": "application/json"})
    collection = mapping(result, "WFS GetFeature did not return GeoJSON")
    features = items(collection.get("features"), "WFS GetFeature returned no features")
    names = {mapping(feature.get("properties"), "feature has no properties").get("name") for feature in features}
    require({"alpha", "beta"} <= names, "WFS GetFeature does not return the seeded alpha/beta features")
    return {"feature_count": len(features)}


def _wcs_capabilities(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    capabilities = client.wcs(_RASTER_SERVICE).capabilities()
    require(_RASTER_COVERAGE in capabilities.coverage_ids, "WCS capabilities do not list the seeded coverage")
    require("GetCoverage" in capabilities.operations, "WCS capabilities do not offer GetCoverage")
    return {"coverage_ids": list(capabilities.coverage_ids), "version": capabilities.version}


def _wcs_describe(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    text = _xml_text(client.wcs(_RASTER_SERVICE).describe_coverage(_RASTER_COVERAGE), "CoverageDescription",
                     "WCS DescribeCoverage")
    require(_RASTER_COVERAGE in text, "WCS DescribeCoverage does not describe the seeded coverage")
    return {"description_bytes": len(text)}


def _wcs_get_coverage(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    from honua_sdk.protocols import WcsGetCoverageRequest

    result = client.wcs(_RASTER_SERVICE).get_coverage(
        _RASTER_COVERAGE, WcsGetCoverageRequest(allow_full_coverage=True))
    require(result.content[:4] in {b"II*\x00", b"MM\x00*"}, "WCS GetCoverage is not a GeoTIFF")
    return {"content_type": result.content_type, "bytes": len(result.content)}


def _wmts_capabilities(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    text = _xml_text(client.wmts(target.service_id).capabilities(), "Capabilities", "WMTS")
    require("WebMercatorQuad" in text or "GoogleMapsCompatible" in text, "WMTS advertises no web mercator set")
    return {"capabilities_bytes": len(text)}


def _wmts_tile(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    text = _xml_text(client.wmts(target.service_id).capabilities(), "Capabilities", "WMTS")
    matrix_set = "WebMercatorQuad" if "WebMercatorQuad" in text else "GoogleMapsCompatible"
    tile = client.wmts(target.service_id).tile(layer=_WMS_LAYER, tile_matrix_set=matrix_set, tile_matrix="0",
                                                tile_row=0, tile_col=0)
    return {"tile_matrix_set": matrix_set, "png_bytes": require_png(tile, "WMTS GetTile did not return a PNG")}


def _odata_service_document(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    entity_sets = items(mapping(client.odata().service_document(), "OData service document is not an object")
                        .get("value"), "OData service document lists no entity sets")
    names = {entry.get("name") for entry in entity_sets if isinstance(entry, dict)}
    require({"Layers", "Features"} <= names, "OData service document lacks Layers/Features")
    return {"entity_sets": sorted(str(name) for name in names)}


def _odata_metadata(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    text = _xml_text(client.odata().metadata(), "edmx:Edmx", "OData $metadata")
    require('Name="Features"' in text, "OData $metadata does not declare the Features entity set")
    return {"csdl_bytes": len(text)}


def _odata_layers(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    layers = items(mapping(client.odata().layers(), "OData layers is not an object").get("value"), "no OData layers")
    names = {layer.get("Name") for layer in layers if isinstance(layer, dict)}
    require("Test Layer" in names, "OData layers do not include the seeded Test Layer")
    return {"layer_count": len(layers)}


def _odata_features(client: HonuaClient, target: ConformanceTarget, bundle: FixtureBundle) -> dict[str, Any]:
    response = mapping(client.odata().features(layer_id=target.layer_id, filter="ObjectId eq 1"),
                       "OData features is not an object")
    rows = items(response.get("value"), "OData features returned no rows")
    require(len(rows) == 1 and rows[0].get("ObjectId") == 1, "OData $filter did not select feature 1")
    geometry = mapping(rows[0].get("Geometry"), "OData feature has no geometry")
    require(geometry.get("coordinates") == [-122.49, 37.71], "OData feature 1 is not the seeded alpha point")
    return {"object_id": rows[0]["ObjectId"]}


def _case(surface: str, operation: str, runner: Any, sdk_method: str, path: str, *, image: bool = False) -> SurfaceCase:
    facets = ("positive", "media-schema") if image else ("positive", "metadata")
    fixture = "tile_get_tile" if image else "feature_describe_service"
    return SurfaceCase(f"{surface}_{operation}".replace("-", "_"), surface, operation, facets, fixture,
                       sdk_method, path, runner)


_WMS = "/ogc/services/{service}/wms"
_WMTS = "/ogc/services/{service}/wmts"
_WCS = "/ogc/services/browser_compat/wcs"
CASES: tuple[SurfaceCase, ...] = (
    _case("wms", "capabilities", _wms_capabilities, "wms(...).capabilities", _WMS),
    _case("wms", "map", _wms_map, "wms(...).map", _WMS, image=True),
    _case("wms", "feature-info", _wms_feature_info, "wms(...).feature_info", _WMS),
    _case("wfs", "capabilities", _wfs_capabilities, "wfs().capabilities", "/wfs"),
    _case("wfs", "describe-feature-type", _wfs_describe, "wfs().describe_feature_type", "/wfs"),
    _case("wfs", "get-feature", _wfs_get_feature, "wfs().get_feature", "/wfs", image=True),
    _case("wcs", "capabilities", _wcs_capabilities, "wcs(...).capabilities", _WCS),
    _case("wcs", "describe-coverage", _wcs_describe, "wcs(...).describe_coverage", _WCS),
    _case("wcs", "get-coverage", _wcs_get_coverage, "wcs(...).get_coverage", _WCS, image=True),
    _case("wmts", "capabilities", _wmts_capabilities, "wmts(...).capabilities", _WMTS),
    _case("wmts", "tile", _wmts_tile, "wmts(...).tile", _WMTS, image=True),
    _case("odata", "service-document", _odata_service_document, "odata().service_document", "/odata"),
    _case("odata", "metadata", _odata_metadata, "odata().metadata", "/odata/$metadata"),
    _case("odata", "layers", _odata_layers, "odata().layers", "/odata/Layers"),
    _case("odata", "features", _odata_features, "odata().features", "/odata/Features", image=True),
)
