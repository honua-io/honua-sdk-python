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
    from honua_sdk.protocols._static_map_models import StaticMapRequest, StaticMapBbox
    from honua_sdk.protocols._temporal_models import TemporalLayerRef, TemporalDiffQuery, TemporalCheckpoint
    from honua_sdk.protocols._version_management_models import CreateVersionOptions
    from honua_sdk.protocols._replica_sync_models import CreateReplicaOptions, ExtractChangesOptions, SynchronizeReplicaOptions
    from honua_sdk._cog_models import CogTileRequest
    from honua_sdk.protocols._zarr_models import ZarrTileRequest
    from honua_sdk.protocols._terrain_models import TerrainTileCoord
    bbox = (-122.5, 37.7, -122.35, 37.84)
    probe("root.query_arrow", lambda: c.query_arrow("test_service", 0).num_rows)
    probe("root.query_parquet", lambda: c.query_parquet("test_service", 0))
    fs = c.feature_server("cert_relations")
    probe("fs.attachments", lambda: fs.query_attachments(20, object_ids=[9001, 9002]))
    probe("fs.related", lambda: fs.query_related_records(21, object_ids=[9101, 9102], relationship_id=1))
    gc = c.geocoder()
    probe("geocode.forward", lambda: gc.forward_geocode("100 Alpha Street"))
    probe("geocode.reverse", lambda: gc.reverse_geocode(37.71, -122.49))
    probe("geocode.suggest", lambda: gc.suggest("100 alp"))
    probe("geocode.batch", lambda: gc.batch_geocode(["100 Alpha Street", "200 Beta Avenue"]))
    vm = c.version_management("test_service")
    probe("vm.service_info", vm.service_info)
    probe("vm.list", vm.list_versions)
    created = {}
    def create():
        r = vm.create_version(CreateVersionOptions(version_name="probe_v1"))
        created["v"] = r
        return r
    probe("vm.create", create)
    def guid():
        v = created["v"]
        return getattr(v, "version_guid", None) or getattr(getattr(v, "version_info", None), "version_guid", None)
    probe("vm.get", lambda: vm.get_version(guid()))
    probe("vm.reconcile", lambda: vm.reconcile(guid()))
    probe("vm.post", lambda: vm.post(guid()))
    probe("vm.delete", lambda: vm.delete_version(guid()))
    rs = c.replica_sync("test_service")
    rep = {}
    def rcreate():
        r = rs.create_replica(CreateReplicaOptions(replica_name="probe2", layers=[0]))
        rep["r"] = r
        return r
    probe("rs.create", rcreate)
    probe("rs.extract", lambda: rs.extract_changes(ExtractChangesOptions(replica_id=rep["r"].replica_id, layers=[0])))
    probe("rs.sync", lambda: rs.synchronize(SynchronizeReplicaOptions(replica_id=rep["r"].replica_id)))
    probe("rs.unregister", lambda: rs.unregister_replica(rep["r"].replica_id))
    rt = c.routing()
    probe("route.info", rt.service_info)
    probe("route.solve", lambda: rt.solve([(-122.49, 37.71), (-122.475, 37.72)]))
    probe("route.sa", lambda: rt.service_area([(-122.49, 37.71)], [5]))
    probe("route.cf", lambda: rt.closest_facility([(-122.49, 37.71)], [(-122.475, 37.72)]))
    probe("route.od", lambda: rt.od_cost_matrix([(-122.49, 37.71)], [(-122.475, 37.72)]))
    tr = c.terrain()
    probe("terrain.rgb_tile", lambda: tr.terrain_rgb_tile(2000, TerrainTileCoord(0, 0, 0)))
    probe("terrain.qm_tile", lambda: tr.quantized_mesh_tile(2000, TerrainTileCoord(0, 0, 0)))
    sc = c.scenes()
    probe("scenes.list", sc.list_scenes)
    probe("scenes.get", lambda: sc.get_scene("cert-browser-polygons"))
    probe("scenes.resolve", lambda: sc.resolve_scene("cert-browser-polygons"))
    probe("scenes.fetch_tile", lambda: sc.fetch_tile("cert-browser-polygons", "tile_0000.glb"))
    cog_id = int(os.environ.get("HONUA_CERT_COG_ID") or 1)
    cog = c.cog()
    probe("cog.tile", lambda: cog.tile(cog_id, CogTileRequest(0, 0, 0)))
    probe("cog.tile14", lambda: cog.tile(cog_id, CogTileRequest(12, 655, 1583)))
    def cogmeta():
        s = cog.open_url(BASE + "/api/v1/rasters/cog/cog/0/1.tif")
        m = s.metadata() if callable(getattr(s, "metadata", None)) else getattr(s, "metadata", None)
        return (repr(m)[:300], cog.check_support(m))
    probe("cog.check_support", cogmeta)
    zl = int(os.environ.get("HONUA_CERT_ZARR_LAYER_ID") or 0)
    z = c.zarr()
    probe("zarr.tile", lambda: z.tile(ZarrTileRequest(layer_id=zl, tile_matrix_set_id="WebMercatorQuad", z=0, x=0, y=0)))
    probe("zarr.tile8", lambda: z.tile(ZarrTileRequest(layer_id=zl, tile_matrix_set_id="WebMercatorQuad", z=8, x=40, y=98, variable="temperature")))
    sm = c.static_map()
    probe("static.url", lambda: sm.url(StaticMapRequest(service_id="test_service", bbox=StaticMapBbox(*bbox))))
    probe("static.fetch", lambda: sm.fetch(StaticMapRequest(service_id="test_service", bbox=StaticMapBbox(*bbox))))
    tp = c.temporal()
    ref = TemporalLayerRef("test_service", 0)
    probe("temporal.caps", lambda: tp.capabilities(ref))
    probe("temporal.asof", lambda: tp.query_as_of(ref))
    probe("temporal.timeline", lambda: tp.feature_timeline(ref, 1))
    orc = c.ogc_records()
    probe("ogcr.search", lambda: orc.search(collection_id="honua-catalog"))
    probe("ogcr.items", lambda: orc.items("honua-catalog"))
    po = c.portal()
    probe("portal.item", lambda: po.item("svc-browser-compat-feature"))
    probe("portal.item_data", lambda: po.item_data("svc-browser-compat-feature"))
    probe("portal.token", lambda: po.generate_token("admin", KEY))
    pr = c.printing()
    probe("print.export", lambda: pr.export_map({"mapOptions": {"extent": {"xmin": -122.5, "ymin": 37.7, "xmax": -122.35, "ymax": 37.84, "spatialReference": {"wkid": 4326}}}, "operationalLayers": [{"url": BASE + "/rest/services/test_service/MapServer", "id": "t"}], "exportOptions": {"outputSize": [400, 300], "dpi": 96}}))
    probe("ogcp.process", lambda: c.ogc_processes().process("honua-geoprocessing"))


async def async_ops() -> None:
    async with AsyncHonuaClient(BASE, api_key=KEY) as ac:
        try:
            stream = ac.feature_stream()
            await asyncio.wait_for(stream.connect(), 20)
            caps = await asyncio.wait_for(stream.get_capabilities(), 20)
            OUT.append({"op": "stream.caps", "ok": short(caps)})
            OUT.append({"op": "stream.sub", "ok": short(repr(await asyncio.wait_for(stream.subscribe(__import__("honua_sdk.realtime", fromlist=["SubscriptionFilter"]).SubscriptionFilter(service_id="test_service", layer_ids=(0,))), 20)))})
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
