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


RAW = ["/ogc/processes/jobs"]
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
    import re
    import time
    from honua_sdk._cog_models import CogTileRequest
    from honua_sdk.protocols._zarr_models import ZarrTileRequest
    from honua_sdk.protocols import PrintExportOptions
    cog_id = int(os.environ.get("HONUA_CERT_COG_ID") or 1)
    probe("cog.tile0", lambda: c.cog().tile(cog_id, CogTileRequest(0, 0, 0)))
    probe("cog.tile12", lambda: c.cog().tile(cog_id, CogTileRequest(12, 655, 1583)))
    zl = int(os.environ.get("HONUA_CERT_ZARR_LAYER_ID") or 0)
    raw(f"/api/v1/admin/zarr-stores?layerId={zl}")
    probe("zarr.tile0", lambda: c.zarr().tile(ZarrTileRequest(layer_id=zl, tile_matrix_set_id="WebMercatorQuad", z=0, x=0, y=0)))
    probe("zarr.tile8", lambda: c.zarr().tile(ZarrTileRequest(layer_id=zl, tile_matrix_set_id="WebMercatorQuad", z=8, x=40, y=98, variable="temperature")))
    caps = c.wfs().capabilities()
    text = caps.decode() if isinstance(caps, (bytes, bytearray)) else str(caps)
    blocks = re.findall(r"<(?:wfs:)?FeatureType>(.*?)</(?:wfs:)?FeatureType>", text, re.S)
    OUT.append({"op": "wfs.types", "ok": short([(re.findall(r"<(?:wfs:)?Name>([^<]+)<", b), re.findall(r"<(?:wfs:)?Title>([^<]+)<", b)) for b in blocks], 3000)})
    tname = next((re.findall(r"<(?:wfs:)?Name>([^<]+)<", b)[0] for b in blocks if "Test Layer" in b), "x")
    probe("wfs.getf", lambda: c.wfs().get_feature(type_names=tname, extra_params={"count": 2, "outputFormat": "application/json"}))
    ins = f'<wfs:Transaction service="WFS" version="2.0.0" xmlns:wfs="http://www.opengis.net/wfs/2.0" xmlns:gml="http://www.opengis.net/gml/3.2" xmlns:honua="http://honua.io/wfs"><wfs:Insert><honua:{tname.split(":")[-1]}><honua:name>probe-wfs</honua:name><honua:geometry><gml:Point srsName="urn:ogc:def:crs:EPSG::4326"><gml:pos>37.74 -122.44</gml:pos></gml:Point></honua:geometry></honua:{tname.split(":")[-1]}></wfs:Insert></wfs:Transaction>'
    probe("wfs.tx_insert", lambda: c.wfs().transaction(ins))
    of = c.ogc_features()
    feat = {"type": "Feature", "geometry": {"type": "Point", "coordinates": [-122.45, 37.75]}, "properties": {"name": "probe-ogc", "status": "active"}}
    made = {}
    probe("ogcf.create", lambda: made.setdefault("id", of.create_item("0", feat)["id"]))
    probe("ogcf.replace", lambda: of.replace_item("0", made["id"], {**feat, "properties": {"name": "probe-ogc-2", "status": "active"}}))
    probe("ogcf.patch", lambda: of.patch_item("0", made["id"], {"properties": {"status": "retired"}}))
    probe("ogcf.item", lambda: of.item("0", made["id"]))
    probe("ogcf.delete", lambda: of.delete_item("0", made["id"]))
    od = c.odata()
    om = {}
    probe("odata.create", lambda: om.setdefault("id", od.create_entity({"name": "probe-odata", "Geometry": {"type": "Point", "coordinates": [-122.46, 37.76]}}, layer_id=0)["ObjectId"]))
    probe("odata.update", lambda: od.update_entity(0, om["id"], {"name": "probe-odata-2", "Geometry": {"type": "Point", "coordinates": [-122.46, 37.76]}}))
    probe("odata.patch", lambda: od.patch_entity(0, om["id"], {"status": "retired"}))
    probe("odata.delete", lambda: od.delete_entity(0, om["id"]))
    op = c.ogc_processes()
    plan = {"inputs": {"plan": {"planId": "sdk-cert", "steps": [{"stepId": "s1", "kind": "geoprocess", "processId": "geometry.buffer", "inputs": {"wkb": "AQEAAAAAAAAAAAAAAAAAAAAAAAAA", "srid": "4326", "distance": "100"}}]}}}
    job = {}
    probe("ogcp.execute", lambda: job.setdefault("r", op.execute("honua-geoprocessing", plan)))
    def jid():
        r = job["r"]
        return r.get("jobID") or r.get("jobId") or r.get("id")
    def poll():
        for _ in range(30):
            st = op.job(jid())
            if st.get("status") in ("successful", "failed", "dismissed"):
                return st
            time.sleep(1)
        return st
    probe("ogcp.job", poll)
    probe("ogcp.results", lambda: op.job_results(jid()))
    probe("ogcp.dismiss", lambda: op.dismiss_job(jid()))
    probe("ogcp.execute2", lambda: job.setdefault("r2", op.execute("honua-geoprocessing", plan)))
    probe("ogcp.dismiss2", lambda: op.dismiss_job(job["r2"].get("jobID") or job["r2"].get("jobId")))
    pr = c.printing()
    web = {"mapOptions": {"extent": {"xmin": -122.5, "ymin": 37.7, "xmax": -122.35, "ymax": 37.84, "spatialReference": {"wkid": 4326}}}, "operationalLayers": [{"url": BASE + "/rest/services/test_service/MapServer", "id": "t"}], "exportOptions": {"outputSize": [400, 300], "dpi": 96}}
    sync = {}
    probe("print.export", lambda: sync.setdefault("r", pr.export_map(web, PrintExportOptions(mode="sync"))))
    probe("print.download_sync", lambda: pr.download_result(sync["r"]).content[:8])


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
