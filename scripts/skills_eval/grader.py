#!/usr/bin/env python3
"""Independent preregistration validator, server fingerprinter, and paired-run grader."""

from __future__ import annotations

import argparse
import datetime
import hashlib
import http.client
import json
import math
import re
import statistics
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit

EVAL_DIR = Path(__file__).resolve().parent
REPO_ROOT = EVAL_DIR.parent.parent
DEFAULT_PREREG = EVAL_DIR / "preregistration.json"
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:[A-Za-z0-9.-]*)?$")
EXPECTED_TASKS = ("build-a-map-app", "connect-data")
HTTP_TIMEOUT_SECONDS = 20


def _https_request(url: str, form_data: dict[str, str] | None = None) -> tuple[int, bytes]:
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError(f"Only https:// URLs are permitted, got {url!r}")
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"
    conn = http.client.HTTPSConnection(parsed.netloc, timeout=HTTP_TIMEOUT_SECONDS)
    try:
        if form_data is None:
            conn.request("GET", path, headers={"Accept": "application/json", "User-Agent": "honua-skills-eval"})
        else:
            payload = urlencode(form_data).encode("utf-8")
            headers = {
                "Accept": "application/json",
                "Content-Type": "application/x-www-form-urlencoded",
                "User-Agent": "honua-skills-eval",
            }
            conn.request("POST", path, body=payload, headers=headers)
        resp = conn.getresponse()
        return resp.status, resp.read()
    finally:
        conn.close()


def _https_json(url: str, form_data: dict[str, str] | None = None) -> dict[str, Any]:
    status, body = _https_request(url, form_data)
    if status != 200:
        raise RuntimeError(f"HTTP {status} from {url}")
    parsed = json.loads(body.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise RuntimeError(f"Expected JSON object from {url}")
    return parsed


def load_preregistration(path: Path = DEFAULT_PREREG) -> dict[str, Any]:
    """Load the preregistration JSON specification."""
    return json.loads(path.read_text(encoding="utf-8"))


def resolve_sdk_version(prereg: dict[str, Any], repo_root: Path = REPO_ROOT) -> str:
    """Resolve the current SDK version from .release-please-manifest.json."""
    manifest = json.loads((repo_root / ".release-please-manifest.json").read_text(encoding="utf-8"))
    key = prereg["sdk"]["manifestKey"]
    version = manifest.get(key)
    if not isinstance(version, str) or not SEMVER_RE.match(version):
        raise ValueError(f"Manifest key {key!r} has invalid version {version!r}")
    return version


def validate_preregistration(prereg_path: Path = DEFAULT_PREREG, repo_root: Path = REPO_ROOT) -> list[str]:
    """Validate preregistration structure and alignment with repository metadata."""
    errors: list[str] = []
    prereg = load_preregistration(prereg_path)
    if prereg.get("schemaVersion") != 1:
        errors.append("preregistration: schemaVersion must be 1")
    evidence = json.loads((repo_root / "skills" / "manifest.json").read_text(encoding="utf-8"))
    if prereg.get("release") != evidence.get("release"):
        errors.append("preregistration: release disagrees with skills/manifest.json")
    server_url = prereg.get("server", {}).get("url")
    if server_url != evidence.get("serverUrl"):
        errors.append("preregistration: server.url disagrees with skills/manifest.json")
    baseline = prereg.get("sdk", {}).get("publishedBaseline", "")
    if not isinstance(baseline, str) or not SEMVER_RE.match(baseline):
        errors.append(f"preregistration: invalid sdk.publishedBaseline {baseline!r}")
    try:
        resolve_sdk_version(prereg, repo_root)
    except (KeyError, ValueError, OSError) as exc:
        errors.append(f"preregistration: {exc}")
    errors.extend(_validate_prereg_tasks(prereg))
    return errors


def _validate_prereg_tasks(prereg: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    bars = prereg.get("bars", {})
    if bars.get("minDistinctModels", 0) < 2:
        errors.append("preregistration: bars.minDistinctModels must be >= 2")
    threshold = bars.get("tieImprovementThreshold", 0.0)
    if not isinstance(threshold, (int, float)) or not (0.0 < threshold < 1.0):
        errors.append("preregistration: bars.tieImprovementThreshold must be between 0 and 1")
    tasks = prereg.get("tasks", {})
    for name in EXPECTED_TASKS:
        checks = tasks.get(name, {}).get("requiredChecks", [])
        if not isinstance(checks, list) or not checks:
            errors.append(f"preregistration: task {name!r} must declare non-empty requiredChecks")
    excluded = {item.get("name") for item in prereg.get("excludedSkills", []) if isinstance(item, dict)}
    if "nl-query" not in excluded:
        errors.append("preregistration: excludedSkills must explicitly record nl-query")
    return errors


def capture_server_fingerprint(server_url: str) -> dict[str, Any]:
    """Capture an independent fingerprint of the live demo server before or after runs."""
    base = server_url.rstrip("/")
    ready_status, _ = _https_request(f"{base}/healthz/ready")
    endpoints = {
        "restServices": f"{base}/rest/services?f=json",
        "ogcFeaturesCollections": f"{base}/ogc/features/collections?f=json",
        "ogcTilesCollections": f"{base}/ogc/tiles/collections?f=json",
    }
    hashes: dict[str, str] = {}
    for key, endpoint in endpoints.items():
        status, payload = _https_request(endpoint)
        if status != 200:
            raise RuntimeError(f"Server fingerprint failed on {endpoint}: HTTP {status}")
        hashes[key] = hashlib.sha256(payload).hexdigest()
    count_url = f"{base}/rest/services/maui-parcels/FeatureServer/1/query?where=1%3D1&returnCountOnly=true&f=json"
    parcel_count = int(_https_json(count_url)["count"])
    return {
        "capturedAt": datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "serverUrl": base,
        "readyStatus": ready_status,
        "hashes": hashes,
        "parcelCount": parcel_count,
    }


def compare_fingerprints(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """Return a list of drift findings between server-before and server-after fingerprints."""
    drift: list[str] = []
    for field in ("serverUrl", "readyStatus", "parcelCount"):
        if before.get(field) != after.get(field):
            drift.append(f"fingerprint drift on {field}: {before.get(field)!r} -> {after.get(field)!r}")
    before_hashes = before.get("hashes", {})
    after_hashes = after.get("hashes", {})
    for key in sorted(set(before_hashes) | set(after_hashes)):
        if before_hashes.get(key) != after_hashes.get(key):
            drift.append(f"fingerprint drift on hashes.{key}")
    return drift


def fetch_live_oracle(prereg: dict[str, Any]) -> dict[str, Any]:
    """Fetch independent oracle ground truth directly from demo.honua.io via HTTPS."""
    base = prereg["server"]["url"].rstrip("/")
    layers = prereg["server"]["layers"]
    parcels = layers["parcels"]
    tmk, prefix = parcels["sampleTmk"], parcels["samplePrefix"]
    count_resp = _https_json(
        f"{base}/rest/services/{parcels['service']}/FeatureServer/{parcels['layerId']}/query"
        "?where=1%3D1&returnCountOnly=true&f=json"
    )
    ogc_prefix = _https_json(
        f"{base}/ogc/features/collections/{parcels['ogcCollectionId']}/items?"
        + urlencode({"filter": f"{parcels['keyField']} LIKE '{prefix}%'", "filter-lang": "cql2-text", "limit": 100, "f": "json"})
    )
    parcel_resp = _https_json(
        f"{base}/rest/services/{parcels['service']}/FeatureServer/{parcels['layerId']}/query?"
        + urlencode({"where": f"{parcels['keyField']}='{tmk}'", "outFields": "*", "outSR": "4326", "f": "json"})
    )
    parcel_feat = parcel_resp["features"][0]
    zoning_vals = _query_spatial_values(base, layers["zoning"], parcel_feat["geometry"])
    flood_vals = _query_spatial_values(base, layers["floodHazard"], parcel_feat["geometry"])
    tiles_resp = _https_json(f"{base}/ogc/tiles/collections/{parcels['ogcCollectionId']}/tiles?f=json")
    return {
        "parcelCount": int(count_resp["count"]),
        "parcelsCollectionId": str(parcels["ogcCollectionId"]),
        "prefixCount": int(ogc_prefix.get("numberMatched", len(ogc_prefix.get("features", [])))),
        "prefixTmks": sorted(str(f["properties"][parcels["keyField"]]) for f in ogc_prefix.get("features", [])),
        "sampleTmk": tmk,
        "sampleTaxacres": float(parcel_feat["attributes"][parcels["acreageField"]]),
        "zoningCodes": zoning_vals["codes"],
        "zoningDistricts": zoning_vals["displays"],
        "floodZones": flood_vals["zones"],
        "tileMatrixSetIds": sorted(str(t["tileMatrixSetId"]) for t in tiles_resp.get("tilesets", [])),
    }


def _query_spatial_values(base: str, layer: dict[str, Any], geometry: dict[str, Any]) -> dict[str, list[str]]:
    fields = [layer[k] for k in ("codeField", "displayField", "zoneField") if k in layer]
    url = f"{base}/rest/services/{layer['service']}/FeatureServer/{layer['layerId']}/query"
    resp = _https_json(
        url,
        {
            "geometry": json.dumps(geometry),
            "geometryType": "esriGeometryPolygon",
            "inSR": "4326",
            "spatialRel": "esriSpatialRelIntersects",
            "outFields": ",".join(fields),
            "returnGeometry": "false",
            "f": "json",
        },
    )
    feats = resp.get("features", [])
    result: dict[str, list[str]] = {}
    if "codeField" in layer:
        result["codes"] = sorted({str(f["attributes"][layer["codeField"]]) for f in feats})
    if "displayField" in layer:
        result["displays"] = sorted({str(f["attributes"][layer["displayField"]]) for f in feats})
    if "zoneField" in layer:
        result["zones"] = sorted({str(f["attributes"][layer["zoneField"]]) for f in feats})
    return result


def grade_connect_data_report(report: dict[str, Any], oracle: dict[str, Any]) -> dict[str, Any]:
    """Grade a Task B (connect-data) output report against the independent oracle."""
    checks = {
        "uses-public-sdk-only": report.get("usesPublicSdkOnly") is True,
        "ogc-collection-discovery": str(report.get("parcelsCollectionId", "")) == str(oracle["parcelsCollectionId"]),
        "ogc-prefix-count": report.get("prefixCount") == oracle["prefixCount"],
        "ogc-prefix-tmks": sorted(str(v) for v in report.get("prefixTmks", [])) == sorted(oracle["prefixTmks"]),
        "geoservices-parcel-lookup": (
            str(report.get("sampleTmk", "")) == str(oracle["sampleTmk"])
            and isinstance(report.get("sampleTaxacres"), (int, float))
            and math.isclose(float(report["sampleTaxacres"]), float(oracle["sampleTaxacres"]), abs_tol=0.002)
        ),
        "spatial-join-zoning": _matches_zoning(report.get("zoningValues", []), oracle),
        "spatial-join-flood-all": sorted(str(v) for v in report.get("floodZones", [])) == sorted(oracle["floodZones"]),
        "tiles-metadata-discovery": bool(
            set(str(v) for v in report.get("tileMatrixSetIds", [])) & set(oracle["tileMatrixSetIds"])
        ),
    }
    return _summarize_grade(checks)


def _accepted_zoning_tokens(oracle: dict[str, Any]) -> set[str]:
    tokens = {str(v) for v in oracle.get("zoningCodes", []) if str(v).strip()}
    for district in oracle.get("zoningDistricts", []):
        text = str(district).strip()
        if not text:
            continue
        tokens.add(text)
        tokens.add(text.split()[0])
    return tokens


def grade_map_app_report(report: dict[str, Any], oracle: dict[str, Any]) -> dict[str, Any]:
    """Grade a Task A (build-a-map-app) inspection report against the independent oracle."""
    card = str(report.get("clickCardText", ""))
    zoning_tokens = _accepted_zoning_tokens(oracle)
    checks = {
        "uses-public-sdk-only": report.get("usesPublicSdkOnly") is True,
        "full-parcel-pagination": int(report.get("loadedParcelCount", 0)) == int(oracle["parcelCount"]),
        "county-zoom-parcels": int(report.get("countyZoomRenderedParcels", 0)) > 0,
        "town-zoom-parcels": int(report.get("townZoomRenderedParcels", 0)) > 0,
        "zoning-overlay-toggle": report.get("zoningToggleIsolated") is True,
        "flood-overlay-toggle": report.get("floodToggleIsolated") is True,
        "click-details-tmk": str(oracle["sampleTmk"]) in card,
        "click-details-zoning": any(token in card for token in zoning_tokens),
        "click-details-flood-all": all(re.search(rf"{re.escape(z)}(?![A-Za-z])", card) for z in oracle["floodZones"]),
        "click-details-acreage": f"{float(oracle['sampleTaxacres']):.3f}" in card,
    }
    return _summarize_grade(checks)


def _matches_zoning(values: Any, oracle: dict[str, Any]) -> bool:
    if not isinstance(values, list) or not values:
        return False
    normalized = sorted(str(v) for v in values)
    return normalized == sorted(oracle["zoningCodes"]) or normalized == sorted(oracle["zoningDistricts"])


def _summarize_grade(checks: dict[str, bool]) -> dict[str, Any]:
    passed = sum(1 for ok in checks.values() if ok)
    total = len(checks)
    return {"checks": checks, "passed": passed, "total": total, "allPassed": passed == total and total > 0}


def evaluate_paired_runs(
    with_skill: list[dict[str, Any]], unaided: list[dict[str, Any]], threshold: float = 0.25
) -> dict[str, Any]:
    """Apply the preregistered PASS and BEATS decision rule across paired runs."""
    if not with_skill or len(with_skill) != len(unaided):
        raise ValueError("with_skill and unaided must be non-empty lists of equal length")
    skill_passed_all = all(r["passed"] == r["total"] and r["total"] > 0 for r in with_skill)
    skill_sum = sum(int(r["passed"]) for r in with_skill)
    unaided_sum = sum(int(r["passed"]) for r in unaided)
    skill_med_s = float(statistics.median(float(r["wallSeconds"]) for r in with_skill))
    unaided_med_s = float(statistics.median(float(r["wallSeconds"]) for r in unaided))
    skill_med_cost = float(statistics.median(float(r["costUsd"]) for r in with_skill))
    unaided_med_cost = float(statistics.median(float(r["costUsd"]) for r in unaided))
    if skill_sum > unaided_sum:
        beats, reason = True, "with-skill passed strictly more checks"
    elif skill_sum == unaided_sum and skill_passed_all:
        time_ok = unaided_med_s > 0 and (unaided_med_s - skill_med_s) / unaided_med_s >= threshold
        cost_ok = unaided_med_cost > 0 and (unaided_med_cost - skill_med_cost) / unaided_med_cost >= threshold
        beats = time_ok and cost_ok
        reason = "both median time and cost reduced >= threshold" if beats else "tie did not meet time+cost threshold"
    else:
        beats, reason = False, "with-skill did not exceed unaided check count"
    return {
        "passed": skill_passed_all,
        "beats": beats,
        "ship": skill_passed_all and beats,
        "withSkillMedianSeconds": skill_med_s,
        "unaidedMedianSeconds": unaided_med_s,
        "withSkillMedianCostUsd": skill_med_cost,
        "unaidedMedianCostUsd": unaided_med_cost,
        "reason": reason,
    }


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for preregistration validation and live server inspection."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("validate-prereg", "capture-fingerprint", "fetch-oracle"))
    args = parser.parse_args(argv)
    if args.command == "validate-prereg":
        errors = validate_preregistration()
        if errors:
            for err in errors:
                print(f"- {err}", file=sys.stderr)
            return 1
        prereg = load_preregistration()
        print(f"preregistration valid: release {prereg['release']}, sdk {prereg['sdk']['package']}=={resolve_sdk_version(prereg)}")
        return 0
    prereg = load_preregistration()
    payload = (
        capture_server_fingerprint(prereg["server"]["url"])
        if args.command == "capture-fingerprint"
        else fetch_live_oracle(prereg)
    )
    print(json.dumps(payload, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
