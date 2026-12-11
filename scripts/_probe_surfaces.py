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
        OUT.append({"raw": path, "status": r.status_code, "body": r.text[:4000]})
    except Exception as exc:  # noqa: BLE001
        OUT.append({"raw": path, "error": repr(exc)})


def probe(label, fn):
    try:
        OUT.append({"op": label, "ok": short(fn())})
    except Exception as exc:  # noqa: BLE001
        OUT.append({"op": label, "err": f"{type(exc).__name__}: {exc}"[:800],
                    "tb": traceback.format_exc()[-600:]})


RAW = ["/ogc/processes/processes/honua-geoprocessing", "/ogc/features/collections/0/items?limit=3",
       "/odata/Features?$top=2", "/api/v1/streaming/features/capabilities"]
_UNUSED = [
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
    from honua_sdk.protocols._temporal_models import TemporalLayerRef, TemporalDiffQuery, TemporalCheckpoint, TemporalRollbackApproval
    from honua_sdk.protocols._zarr_models import ZarrStoreRegistration, ZarrReadinessOptions
    from honua_sdk.protocols._terrain_models import ElevationPointQuery, ElevationProfileQuery
    tp = c.temporal()
    ref = TemporalLayerRef("test_service", 0)
    caps = {}
    probe("temporal.caps", lambda: caps.setdefault("c", tp.capabilities(ref)))
    gen = lambda: caps["c"].current_generation
    probe("temporal.diff", lambda: tp.diff(ref, TemporalDiffQuery(TemporalCheckpoint.at_generation(1))))
    plan = {}
    probe("temporal.plan", lambda: plan.setdefault("p", tp.plan_rollback(ref, TemporalCheckpoint.at_generation(gen()))))
    probe("temporal.exec", lambda: tp.execute_rollback(plan["p"], TemporalRollbackApproval(reason="certification")))
    tr = c.terrain()
    probe("terrain.qm_meta", lambda: tr.quantized_mesh_metadata(2000))
    probe("terrain.rgb_meta", lambda: tr.terrain_rgb_metadata(2000))
    probe("terrain.value", lambda: tr.elevation_value(2000, ElevationPointQuery(-122.42, 37.77)))
    probe("terrain.profile", lambda: tr.elevation_profile(2000, ElevationProfileQuery("LINESTRING(-122.43 37.76, -122.41 37.78)", sample_count=5)))
    cog_id = int(os.environ.get("HONUA_CERT_COG_ID") or 1)
    probe("cog.tile", lambda: c.cog().tile(cog_id, __import__("honua_sdk._cog_models", fromlist=["x"]).CogTileRequest(0, 0, 0)))
    probe("cog.check_support", lambda: c.cog().check_support(c.cog().open_url(BASE + "/api/v1/rasters/cog/cog/0/1.tif").inspect()))
    zl = int(os.environ.get("HONUA_CERT_ZARR_LAYER_ID") or 0)
    raw(f"/api/v1/admin/zarr-stores?layerId={zl}")
    raw(f"/api/v1/admin/cloud-rasters?layerId=2000")
    probe("zarr.tile", lambda: c.zarr().tile(__import__("honua_sdk.protocols._zarr_models", fromlist=["x"]).ZarrTileRequest(layer_id=zl, tile_matrix_set_id="WebMercatorQuad", z=0, x=0, y=0)))
    of = c.ogc_features()
    feat = {"type": "Feature", "geometry": {"type": "Point", "coordinates": [-122.45, 37.75]}, "properties": {"name": "probe-ogc", "status": "active"}}
    made = {}
    def ocreate():
        r = of.create_item("0", feat)
        made["r"] = r
        return r
    probe("ogcf.create", ocreate)
    probe("ogcf.items", lambda: of.items("0", params={"limit": 50}) if hasattr(of, "items") else None)
    od = c.odata()
    probe("odata.create", lambda: od.create_entity({"name": "probe-odata", "Geometry": {"type": "Point", "coordinates": [-122.46, 37.76]}}, layer_id=0))
    probe("wfs.tx", lambda: c.wfs().transaction('<wfs:Transaction service="WFS" version="2.0.0" xmlns:wfs="http://www.opengis.net/wfs/2.0" xmlns:fes="http://www.opengis.net/fes/2.0"><wfs:Delete typeName="honua:test_service_0"><fes:Filter><fes:ResourceId rid="test_service_0.999999"/></fes:Filter></wfs:Delete></wfs:Transaction>'))
    raw("/wfs?service=WFS&request=GetCapabilities&version=2.0.0")
    op = c.ogc_processes()
    probe("ogcp.process", lambda: op.process("honua-geoprocessing"))
    probe("ogcp.list", lambda: op.processes() if hasattr(op, "processes") else None)
    pr = c.printing()
    web = {"mapOptions": {"extent": {"xmin": -122.5, "ymin": 37.7, "xmax": -122.35, "ymax": 37.84, "spatialReference": {"wkid": 4326}}}, "operationalLayers": [{"url": BASE + "/rest/services/test_service/MapServer", "id": "t"}], "exportOptions": {"outputSize": [400, 300], "dpi": 96}}
    job = {}
    probe("print.submit", lambda: job.setdefault("j", pr.submit_job(web)))
    probe("print.wait", lambda: pr.wait_for_job(job["j"].job_id))
    probe("print.status", lambda: pr.job_status(job["j"].job_id))
    probe("print.result", lambda: pr.job_result(job["j"].job_id))
    probe("print.download", lambda: pr.download_result(pr.job_result(job["j"].job_id)).content[:8])


async def async_ops() -> None:
    from honua_sdk.realtime import SubscriptionFilter
    async with AsyncHonuaClient(BASE, api_key=KEY) as ac:
        try:
            stream = ac.feature_stream()
            await asyncio.wait_for(stream.connect(), 20)
            OUT.append({"op": "stream.caps", "ok": short(await asyncio.wait_for(stream.get_capabilities(), 20))})
            sub = await asyncio.wait_for(stream.subscribe(SubscriptionFilter(service_id="test_service", layer_ids=(0,))), 20)
            OUT.append({"op": "stream.sub", "ok": short(repr(sub))})
            sid = getattr(sub, "subscription_id", None) or getattr(sub, "id", None) or sub
            await asyncio.wait_for(stream.unsubscribe(sid), 20)
            OUT.append({"op": "stream.unsub", "ok": "done"})
            await stream.close()
        except Exception as exc:  # noqa: BLE001
            OUT.append({"op": "stream", "err": f"{type(exc).__name__}: {exc}"[:800], "tb": traceback.format_exc()[-900:]})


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
