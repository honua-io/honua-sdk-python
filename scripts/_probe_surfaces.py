"""Temporary discovery probe; removed before review."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import traceback

import httpx

from honua_sdk import AsyncHonuaClient, HonuaClient

BASE = os.environ["HONUA_BASE_URL"].rstrip("/")
KEY = os.environ.get("HONUA_API_KEY")
OUT: list[dict] = []


def short(value, limit=600):
    try:
        if isinstance(value, (bytes, bytearray)):
            return f"<bytes {len(value)}> {bytes(value[:40])!r}"
        if hasattr(value, "__dataclass_fields__"):
            return (repr(value))[:limit]
        return json.dumps(value, default=repr)[:limit]
    except Exception:  # noqa: BLE001
        return repr(value)[:limit]


def raw(path):
    try:
        r = httpx.get(BASE + path, headers={"X-API-Key": KEY} if KEY else {}, timeout=30)
        OUT.append({"raw": path, "status": r.status_code, "body": r.text[:1500]})
    except Exception as exc:  # noqa: BLE001
        OUT.append({"raw": path, "error": repr(exc)})


def probe(label, fn):
    try:
        OUT.append({"op": label, "ok": short(fn())})
    except Exception as exc:  # noqa: BLE001
        OUT.append({"op": label, "err": f"{type(exc).__name__}: {exc}"[:800],
                    "tb": traceback.format_exc()[-600:]})


RAW = [
    "/rest/services?f=json", "/rest/services/test_service/FeatureServer?f=json",
    "/rest/services/browser_compat/FeatureServer?f=json", "/rest/services/test_service/MapServer?f=json",
    "/rest/services/browser_compat/ImageServer?f=json", "/rest/services/test_service/ImageServer?f=json",
    "/rest/services/cert_auth_raster/ImageServer?f=json",
    "/rest/services/test_service/VectorTileServer?f=json", "/rest/services/Utilities?f=json",
    "/rest/services/Utilities/PrintingTools/GPServer?f=json", "/rest/services/Routing?f=json",
    "/rest/services/test_service/FeatureServer/0?f=json",
    "/rest/services/test_service/VersionManagementServer?f=json",
    "/rest/services/Utilities/Geometry/GeometryServer?f=json",
    "/rest/services/World/GeocodeServer?f=json",
    "/ogc/features/collections", "/ogc/maps", "/ogc/tiles/collections", "/ogc/coverages/collections",
    "/ogc/records/collections", "/ogc/processes/processes", "/stac/collections", "/stac",
    "/odata", "/api/scenes", "/scenes", "/api/v1/capabilities", "/api/v1/temporal/services",
    "/terrain", "/elevation", "/api/v1/admin/zarr-stores", "/api/v1/admin/cloud-rasters",
    "/api/v1/cloud-rasters", "/api/v1/admin/raster-artifacts/cog", "/tiles/0/tile.json",
    "/api/v1/tiles/pmtiles/pmtiles/test_service/0/WebMercatorQuad.pmtiles",
    "/sharing/rest/info?f=json", "/sharing/rest/search?q=&f=json", "/api/v1/admin/routing",
    "/api/v1/admin/terrain", "/api/v1/admin/elevation", "/api/v1/admin/scenes",
    "/ogc/services/test_service/wms?service=WMS&request=GetCapabilities",
    "/ogc/services/test_service/wmts?service=WMTS&request=GetCapabilities",
    "/ogc/services/svc-browser-compat-image/wcs?service=WCS&request=GetCapabilities",
    "/wfs?service=WFS&request=GetCapabilities", "/healthz/ready",
]


def sync_ops(c: HonuaClient) -> None:
    from honua_sdk.protocols._coverage_models import CoverageRequest, WcsGetCoverageRequest
    from honua_sdk.protocols._pmtiles_models import PmtilesTileCoords
    from honua_sdk.protocols._static_map_models import StaticMapRequest
    from honua_sdk.protocols._temporal_models import TemporalLayerRef
    from honua_sdk.protocols._terrain_models import ElevationPointQuery, ElevationProfileQuery, TerrainTileCoord
    from honua_sdk.protocols._vector_tiles_models import VectorTileCoord, VectorTileMapRequest
    from honua_sdk.protocols._version_management_models import CreateVersionOptions
    from honua_sdk.protocols._replica_sync_models import CreateReplicaOptions
    from honua_sdk._cog_models import CogTileRequest
    from honua_sdk.protocols._zarr_models import ZarrTileRequest
    bbox = (-122.5, 37.7, -122.35, 37.84)
    probe("root.readiness", c.readiness)
    probe("root.capabilities", c.capabilities)
    probe("root.query_arrow", lambda: c.query_arrow("test_service", 0))
    probe("root.query_parquet", lambda: c.query_parquet("test_service", 0))
    fs = c.feature_server("test_service")
    probe("fs.metadata", fs.metadata)
    probe("fs.attachments", lambda: fs.query_attachments(0, object_ids=[1]))
    probe("fs.related", lambda: fs.query_related_records(0, object_ids=[1], relationship_id=0))
    ms = c.map_server("test_service")
    probe("ms.metadata", ms.metadata)
    probe("ms.layer_metadata", lambda: ms.layer_metadata(0))
    probe("ms.export", lambda: ms.export(bbox))
    probe("ms.identify", lambda: ms.identify(geometry={"x": -122.49, "y": 37.71}, map_extent=bbox,
                                             image_display="400,400,96"))
    probe("ms.tile", lambda: ms.tile(0, 0, 0))
    for sid in ("browser_compat", "test_service", "cert_auth_raster", None):
        im = c.image_server(sid)
        probe(f"im[{sid}].metadata", im.metadata)
    im = c.image_server("browser_compat")
    probe("im.export_image", lambda: im.export_image(bbox))
    probe("im.identify", lambda: im.identify({"x": -122.49, "y": 37.71}))
    probe("im.query", im.query)
    probe("im.tile", lambda: im.tile(0, 0, 0))
    g = c.geometry_server()
    probe("geo.metadata", g.metadata)
    pt = {"geometryType": "esriGeometryPoint", "geometries": [{"x": -122.49, "y": 37.71}]}
    probe("geo.project", lambda: g.project(pt, in_sr=4326, out_sr=3857))
    probe("geo.buffer", lambda: g.buffer(pt, in_sr=4326, distances=[10], unit="9001"))
    probe("geo.simplify", lambda: g.simplify({"geometryType": "esriGeometryPolygon", "geometries": [
        {"rings": [[[0, 0], [0, 1], [1, 1], [1, 0], [0, 0]]]}]}, sr=4326))
    vt = c.vector_tiles("test_service")
    probe("vt.metadata", vt.metadata)
    probe("vt.style", vt.style)
    probe("vt.tile", lambda: vt.tile(VectorTileCoord(0, 0, 0)))
    probe("vt.tilemap", lambda: vt.tilemap(VectorTileMapRequest(0, 0, 0)))
    probe("vt.sprite", vt.sprite)
    probe("vt.glyphs", lambda: vt.glyphs("Noto Sans Regular", "0-255"))
    pr = c.printing()
    probe("print.templates", pr.list_templates)
    probe("print.task_info", pr.task_info)
    gc = c.geocoder()
    probe("geocode.forward", lambda: gc.forward_geocode("1 Main St"))
    probe("geocode.reverse", lambda: gc.reverse_geocode(37.71, -122.49))
    probe("geocode.suggest", lambda: gc.suggest("Main"))
    probe("geocode.batch", lambda: gc.batch_geocode(["1 Main St"]))
    vm = c.version_management("test_service")
    probe("vm.service_info", vm.service_info)
    probe("vm.list", vm.list_versions)
    probe("vm.create", lambda: vm.create_version(CreateVersionOptions(version_name="probe_v1")))
    rs = c.replica_sync("test_service")
    probe("rs.create", lambda: rs.create_replica(CreateReplicaOptions(replica_name="probe", layers=[0])))
    rt = c.routing()
    probe("route.info", rt.service_info)
    probe("route.solve", lambda: rt.solve([(-122.49, 37.71), (-122.475, 37.72)]))
    tr = c.terrain()
    for ds in ("browser_compat", "2000", 2000, "test_service"):
        probe(f"terrain.qm_meta[{ds}]", lambda ds=ds: tr.quantized_mesh_metadata(ds))
        probe(f"terrain.rgb_meta[{ds}]", lambda ds=ds: tr.terrain_rgb_metadata(ds))
        probe(f"terrain.value[{ds}]", lambda ds=ds: tr.elevation_value(ds, ElevationPointQuery(-122.49, 37.71)))
    probe("terrain.rgb_tile", lambda: tr.terrain_rgb_tile("browser_compat", TerrainTileCoord(0, 0, 0)))
    probe("terrain.qm_tile", lambda: tr.quantized_mesh_tile("browser_compat", TerrainTileCoord(0, 0, 0)))
    probe("terrain.profile", lambda: tr.elevation_profile("browser_compat", ElevationProfileQuery(
        line="LINESTRING(-122.49 37.71,-122.47 37.72)")))
    el = c.elevation()
    for ds in ("browser_compat", "2000"):
        probe(f"elev.value[{ds}]", lambda ds=ds: el.value(ds, x=-122.49, y=37.71))
        probe(f"elev.profile[{ds}]", lambda ds=ds: el.profile(ds, line="LINESTRING(-122.49 37.71,-122.47 37.72)"))
    sc = c.scenes()
    probe("scenes.list", sc.list_scenes)
    probe("scenes.get", lambda: sc.get_scene("cert-browser-polygons"))
    probe("scenes.resolve", lambda: sc.resolve_scene("cert-browser-polygons"))
    probe("scenes.tileset", lambda: sc.get_tileset("cert-browser-polygons"))
    pm = c.pmtiles()
    tgt = "/api/v1/tiles/pmtiles/pmtiles/test_service/0/WebMercatorQuad.pmtiles"
    probe("pm.header", lambda: pm.header(tgt))
    probe("pm.describe", lambda: pm.describe(tgt))
    probe("pm.tile", lambda: pm.tile(tgt, PmtilesTileCoords(0, 0, 0)))
    probe("pm.tilejson", lambda: pm.tilejson(0))
    cog = c.cog()
    probe("cog.tile", lambda: cog.tile(1, CogTileRequest(0, 0, 0)))
    probe("cog.open_url", lambda: cog.open_url(BASE + "/api/v1/rasters/cog/0/1.tif"))
    z = c.zarr()
    probe("zarr.tile", lambda: z.tile(ZarrTileRequest(layer_id=0, tile_matrix_set_id="WebMercatorQuad", z=0, x=0, y=0)))
    probe("zarr.meta", lambda: z.read_array_metadata("/zarr/probe"))
    sm = c.static_map()
    probe("static.fetch", lambda: sm.fetch(StaticMapRequest(service_id="test_service")))
    tp = c.temporal()
    probe("temporal.caps", lambda: tp.capabilities(TemporalLayerRef("test_service", 0)))
    probe("temporal.asof", lambda: tp.query_as_of(TemporalLayerRef("test_service", 0)))
    probe("odata.svc", lambda: c.odata().service_document())
    probe("odata.meta", lambda: c.odata().metadata())
    probe("odata.layers", lambda: c.odata().layers())
    probe("odata.features", lambda: c.odata().features(layer_id=0, top=2))
    of = c.ogc_features()
    probe("ogcf.landing", of.landing)
    probe("ogcf.collections", of.collections)
    om = c.ogc_maps()
    probe("ogcm.landing", om.landing)
    probe("ogcm.collection_map", lambda: om.collection_map("0", bbox=bbox))
    ot = c.ogc_tiles()
    probe("ogct.landing", ot.landing)
    probe("ogct.collections", ot.collections)
    probe("ogct.tms", ot.tile_matrix_sets)
    probe("ogct.tile", lambda: ot.tile("WebMercatorQuad", "0", 0, 0, collection_id="0"))
    oc = c.ogc_coverages()
    probe("ogcc.landing", oc.landing)
    probe("ogcc.collections", oc.collections)
    orc = c.ogc_records()
    probe("ogcr.landing", orc.landing)
    probe("ogcr.collections", orc.collections)
    probe("ogcr.search", lambda: orc.search())
    op = c.ogc_processes()
    probe("ogcp.landing", op.landing)
    probe("ogcp.jobs", op.jobs)
    st = c.stac()
    probe("stac.catalog", st.catalog)
    probe("stac.collections", st.collections)
    probe("stac.search", lambda: st.search())
    probe("wms.caps", lambda: c.wms("test_service").capabilities())
    probe("wms.map", lambda: c.wms("test_service").map(layers="0", bbox=bbox, width=64, height=64))
    probe("wfs.caps", lambda: c.wfs().capabilities())
    probe("wfs.dft", lambda: c.wfs().describe_feature_type())
    probe("wmts.caps", lambda: c.wmts("test_service").capabilities())
    for sid in ("svc-browser-compat-image", "browser_compat", "test_service"):
        probe(f"wcs[{sid}].caps", lambda sid=sid: c.wcs(sid).capabilities())
    probe("wcs.getcov", lambda: c.wcs("browser_compat").get_coverage("2000", WcsGetCoverageRequest(allow_full_coverage=True)))
    probe("ogcc.cov", lambda: oc.get_coverage("2000", CoverageRequest(allow_full_coverage=True)))
    po = c.portal()
    probe("portal.info", po.info)
    probe("portal.self", po.portal_self)
    probe("portal.search", lambda: po.search(""))


async def async_ops() -> None:
    async with AsyncHonuaClient(BASE, api_key=KEY) as ac:
        try:
            stream = ac.feature_stream()
            await asyncio.wait_for(stream.connect(), 20)
            caps = await asyncio.wait_for(stream.get_capabilities(), 20)
            OUT.append({"op": "stream.caps", "ok": short(caps)})
            await stream.close()
        except Exception as exc:  # noqa: BLE001
            OUT.append({"op": "stream", "err": f"{type(exc).__name__}: {exc}"[:800]})


def main() -> int:
    for path in RAW:
        raw(path)
    with HonuaClient(BASE, api_key=KEY) as c:
        sync_ops(c)
    asyncio.run(async_ops())
    out = sys.argv[1] if len(sys.argv) > 1 else "probe.json"
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(OUT, fh, indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
