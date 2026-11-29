"""Emit non-promoting installed-SDK scene contract evidence for honua-server#3381.

Verifies the installed ``honua-sdk`` distribution against the exact pinned
golden scene contract fixtures from ``honua-io/honua-server`` and emits a
machine-readable JSON evidence receipt. This evidence is explicitly
non-promoting: ``scene.catalog`` promotion remains deferred on
``honua-io/geospatial-grpc#90``, ``honua-io/honua-server#3437``, and the
coordinating ``honua-io/honua-server#3381`` lane.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import importlib.metadata
import json
import platform
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

import honua_sdk
from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.protocols import (
    SCENE_ACCESS_ENVELOPE_CONTRACT_VERSION,
    HonuaSceneContentKinds,
    HonuaSceneServingFormats,
    SceneAccessSessionOptions,
    SceneEndpointFetchOptions,
)

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FIXTURES_DIR = ROOT / "tests" / "fixtures" / "scenes" / "contracts"
_EVIDENCE_SCHEMA_VERSION = "honua.scene-contract-evidence.v1"
_SYNTHETIC_CHECK_SECRET = "evidence-ephemeral-token-never-persisted"  # noqa: S105 -- local mock token
_EVIDENCE_CLOCK = datetime(2026, 8, 22, 0, 5, 0, tzinfo=UTC)


def _load_fixtures(fixtures_dir: Path) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    manifest = json.loads((fixtures_dir / "MANIFEST.json").read_text(encoding="utf-8"))
    fixtures: dict[str, dict[str, Any]] = {}
    for name, meta in manifest["files"].items():
        raw = (fixtures_dir / name).read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if digest != meta["sha256"]:
            raise ValueError(f"Fixture {name} SHA-256 mismatch: expected {meta['sha256']}, got {digest}.")
        fixtures[name] = json.loads(raw.decode("utf-8"))
    return manifest, fixtures


def _build_evidence_handler(
    fixtures: dict[str, dict[str, Any]],
    seen_foreign_auth: list[bool],
) -> Callable[[httpx.Request], httpx.Response]:
    envelope = {**fixtures["scene-access-envelope.v1.json"], "token": _SYNTHETIC_CHECK_SECRET}
    static_routes: dict[str, dict[str, Any]] = {
        "/api/scenes": fixtures["scene-list.v1.json"],
        "/api/scenes/downtown-buildings": fixtures["scene-metadata.v1.json"],
        "/api/scenes/downtown-buildings/resolve": fixtures["scene-resolve-public.v1.json"],
        "/api/scenes/protected-campus/resolve": fixtures["scene-resolve-protected.v1.json"],
        "/api/scenes/lidar-harbor/resolve": fixtures["scene-resolve-copc.v1.json"],
        "/scenes/downtown-buildings/tileset.json": {"asset": {"version": "1.1"}, "root": {"geometricError": 0}},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "evil.example.test":
            has_hdr = any(k.lower() in {"x-honua-token", "authorization", "x-api-key"} for k in request.headers)
            seen_foreign_auth.append(has_hdr or "token" in request.url.params)
            return httpx.Response(200, content=b"foreign-bytes")
        if request.url.path in static_routes:
            return httpx.Response(200, json=static_routes[request.url.path])
        if request.url.path == "/scenes/protected-campus/access-envelope" and request.method == "POST":
            return httpx.Response(200, json=envelope)
        if request.url.path == "/scenes/protected-campus/tileset.json":
            if request.headers.get("X-Honua-Token") != _SYNTHETIC_CHECK_SECRET:
                return httpx.Response(401, json={"error": "missing token"})
            return httpx.Response(
                200,
                json={"asset": {"version": "1.1"}, "root": {"content": {"uri": "tiles/0.b3dm"}}},
                headers={"Cache-Control": "private, no-store", "Vary": "X-Honua-Token"},
            )
        if request.url.path == "/scenes/protected-campus/tiles/redirect":
            return httpx.Response(302, headers={"Location": "https://evil.example.test/tiles/0.b3dm"})
        return httpx.Response(404, json={"error": "not found"})

    return handler


def _run_public_and_protected_checks(fixtures: dict[str, dict[str, Any]]) -> dict[str, bool]:
    seen_foreign_auth: list[bool] = []
    transport = httpx.MockTransport(_build_evidence_handler(fixtures, seen_foreign_auth))
    with HonuaClient("https://maps.example.test", api_key="host-key", transport=transport) as client:
        scenes = client.scenes()
        catalog = scenes.list_scenes()
        metadata = scenes.get_scene("downtown-buildings")
        public_res = scenes.resolve_scene("downtown-buildings")
        protected_res = scenes.resolve_scene("protected-campus")
        copc_res = scenes.resolve_scene("lidar-harbor")
        public_ep = public_res.select_endpoint(endpoint_format=HonuaSceneServingFormats.THREE_D_TILES)
        protected_ep = protected_res.select_endpoint(endpoint_format=HonuaSceneServingFormats.THREE_D_TILES)
        assert public_ep is not None and protected_ep is not None
        public_tileset = scenes.fetch_endpoint_json(public_ep)
        with scenes.acquire_access_session(protected_ep, SceneAccessSessionOptions(clock=lambda: _EVIDENCE_CLOCK)) as sess:
            protected_tileset = scenes.fetch_endpoint_json(protected_ep, SceneEndpointFetchOptions(session=sess))
            sess.fetch("https://maps.example.test/scenes/protected-campus/tiles/redirect")
            session_repr = repr(sess)

    serialized = json.dumps(
        {"catalog": [dataclasses.asdict(x) for x in catalog], "metadata": dataclasses.asdict(metadata),
         "protected": dataclasses.asdict(protected_res), "copc": dataclasses.asdict(copc_res)},
        default=str,
    )
    assert _SYNTHETIC_CHECK_SECRET not in serialized and _SYNTHETIC_CHECK_SECRET not in session_repr
    assert seen_foreign_auth == [False]
    assert metadata.serving_format == HonuaSceneServingFormats.THREE_D_TILES
    assert metadata.content_kind == HonuaSceneContentKinds.BUILDINGS
    assert copc_res.serving_format == HonuaSceneServingFormats.COPC
    assert public_tileset["asset"]["version"] == "1.1" and protected_tileset["asset"]["version"] == "1.1"
    assert isinstance(AsyncHonuaClient("https://maps.example.test").scenes().root, str)
    return {
        "goldenDiscoveryPackConsumed": True,
        "publicResolvedEndpointFetch": True,
        "protectedPostAffordanceAcquisition": True,
        "protectedHeaderTransportScoped": True,
        "redirectCredentialsStripped": True,
        "zeroTokenLeakageInDataclassesAndRepr": True,
    }


def _installed_sdk_version() -> str:
    try:
        return importlib.metadata.distribution("honua-sdk").version
    except importlib.metadata.PackageNotFoundError:
        return honua_sdk.__version__


def collect_scene_contract_evidence(
    fixtures_dir: Path = DEFAULT_FIXTURES_DIR,
    *,
    server_source: str | None = None,
) -> dict[str, Any]:
    """Run installed-SDK scene contract checks and return a non-promoting evidence payload."""
    manifest, fixtures = _load_fixtures(fixtures_dir)
    return {
        "schemaVersion": _EVIDENCE_SCHEMA_VERSION,
        "promoting": False,
        "targetCoordinatingIssue": "honua-io/honua-server#3381",
        "promotionBlockedBy": [
            "honua-io/geospatial-grpc#90",
            "honua-io/honua-server#3437",
            "honua-io/honua-server#3381",
        ],
        "sdkPackage": {
            "name": "honua-sdk",
            "version": _installed_sdk_version(),
            "moduleFile": str(Path(honua_sdk.__file__).resolve()),
        },
        "serverSource": {
            "repository": server_source or manifest["serverRepository"],
            "fixtureRevision": manifest["fixtureRevision"],
            "sourcePr": manifest["sourcePr"],
            "contractVersion": SCENE_ACCESS_ENVELOPE_CONTRACT_VERSION,
            "fixtures": manifest["files"],
        },
        "runtime": {"pythonVersion": platform.python_version(), "httpxVersion": httpx.__version__},
        "authPosture": {
            "public": "anonymous-resolved-endpoint",
            "protected": "post-access-envelope-opaque-scoped-session",
            "preferredTransport": "header:X-Honua-Token",
            "fallbackTransport": "query:token",
            "redirectPolicy": "strip-before-redirect-revalidate-exact-scope",
        },
        "grpcDelivery": {
            "exposed": False,
            "deferredOn": ["honua-io/geospatial-grpc#90", "honua-io/honua-server#3437"],
        },
        "checks": _run_public_and_protected_checks(fixtures),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures-dir", type=Path, default=DEFAULT_FIXTURES_DIR)
    parser.add_argument("--server-source", default=None)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)
    rendered = json.dumps(
        collect_scene_contract_evidence(args.fixtures_dir, server_source=args.server_source),
        indent=2,
        sort_keys=True,
    ) + "\n"
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
