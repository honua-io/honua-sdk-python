"""Negative scope, redirect boundary, zero-leakage, redaction, and evidence receipt tests."""

from __future__ import annotations

import copy
import dataclasses
import importlib.util
import json
import logging
import pickle
import traceback
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from honua_sdk import (
    AsyncHonuaClient,
    HonuaAuthError,
    HonuaClient,
    HonuaHttpError,
    HonuaRateLimitError,
    HonuaTimeoutError,
    HonuaTransportError,
)
from honua_sdk.protocols import (
    HonuaSceneAccessSessionAffordance,
    HonuaSceneAssetScope,
    HonuaSceneError,
    SceneAccessSessionOptions,
    is_url_in_asset_scope,
    resolve_nested_scene_url,
)

CONTRACTS_DIR = Path(__file__).resolve().parent / "fixtures" / "scenes" / "contracts"
_FIXTURE_CLOCK = datetime(2026, 8, 22, 0, 5, 0, tzinfo=UTC)
_SECRET_TOKEN = "eyJzY2VuZUlkIjoicHJvdGVjdGVkLWNhbXB1cyJ9.supersecret9876543210abcdef"
_HOST_API_KEY = "host-client-api-key-never-for-assets"


def _load_contract(name: str) -> dict[str, Any]:
    data = json.loads((CONTRACTS_DIR / name).read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _envelope(overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = _load_contract("scene-access-envelope.v1.json")
    payload["token"] = _SECRET_TOKEN
    if overrides:
        payload.update(overrides)
    return payload


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.parametrize(
    "case",
    [
        ("https://maps.example.test/scenes/protected-campus/tileset.json", True),
        ("https://maps.example.test:443/scenes/protected-campus/tiles/0.b3dm", True),
        ("https://MAPS.EXAMPLE.TEST/scenes/protected-campus/sub/tileset.json", True),
        ("https://maps.example.test/scenes/protected-campus/sub/../tiles/0.b3dm", False),
        ("https://maps.example.test/scenes/protected-campus/./tiles/0.b3dm", False),
        ("https://maps.example.test/scenes/protected-campus/%252e%252e/other/tiles/0.b3dm", False),
        ("https://maps.example.test/scenes/protected-campus/tiles%00.b3dm", False),
        ("https://maps.example.test/scenes/protected-campus/%5c/tiles/0.b3dm", False),
        ("https://user:pass@maps.example.test/scenes/protected-campus/tiles/0.b3dm", False),
        ("https://user@maps.example.test/scenes/protected-campus/tiles/0.b3dm", False),
        ("https://evil.example.test/scenes/protected-campus/tiles/0.b3dm", False),
        ("https://maps.example.test.evil.com/scenes/protected-campus/tiles/0.b3dm", False),
        ("https://maps.example.test:8443/scenes/protected-campus/tiles/0.b3dm", False),
        ("http://maps.example.test/scenes/protected-campus/tiles/0.b3dm", False),
        ("http://maps.example.test:443/scenes/protected-campus/tiles/0.b3dm", False),
        ("https://maps.example.test/scenes/protected-campus-evil/tiles/0.b3dm", False),
        ("https://maps.example.test/scenes/protected-campus/../other/tiles/0.b3dm", False),
        ("https://maps.example.test/scenes/protected-campus/%2e%2e/other/tiles/0.b3dm", False),
        ("https://maps.example.test/scenes/protected-campus/%2f/tiles/0.b3dm", False),
        ("https://maps.example.test/scenes/protected-campus\\..\\other", False),
        ("https://maps.example.test/SCENES/protected-campus/tiles/0.b3dm", False),
        ("file:///scenes/protected-campus/tiles/0.b3dm", False),
    ],
)
def test_exact_asset_scope_canonicalization_boundaries(case: tuple[str, bool]) -> None:
    candidate_url, expected = case
    scopes = (
        HonuaSceneAssetScope(scheme="https", host="maps.example.test", port=443, path_prefix="/scenes/protected-campus/"),
    )
    assert is_url_in_asset_scope(candidate_url, scopes) is expected


@pytest.mark.parametrize("transport_kind", ["header", "query"])
@pytest.mark.parametrize(
    "out_of_scope_target",
    [
        "https://evil.example.test/scenes/protected-campus/tiles/0.b3dm",
        "https://maps.example.test:8443/scenes/protected-campus/tiles/0.b3dm",
        "https://maps.example.test/scenes/protected-campus-evil/tiles/0.b3dm",
        "https://maps.example.test/scenes/protected-campus/../other-scene/tiles/0.b3dm",
        "https://maps.example.test/scenes/protected-campus/%2e%2e/other-scene/tiles/0.b3dm",
        "http://maps.example.test/scenes/protected-campus/tiles/0.b3dm",
    ],
)
def test_out_of_scope_nested_and_redirect_targets_never_receive_credentials(
    transport_kind: str,
    out_of_scope_target: str,
) -> None:
    protected_res = _load_contract("scene-resolve-protected.v1.json")
    envelope = _envelope()
    requests_seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(request)
        if request.url.path == "/api/scenes/protected-campus/resolve":
            return httpx.Response(200, json=protected_res)
        if request.url.path == "/scenes/protected-campus/access-envelope":
            return httpx.Response(200, json=envelope)
        if request.url.path == "/scenes/protected-campus/redirect-out":
            return httpx.Response(302, headers={"Location": out_of_scope_target})
        return httpx.Response(200, content=b"ok")

    with HonuaClient("https://maps.example.test", api_key=_HOST_API_KEY, transport=httpx.MockTransport(handler)) as cli:
        endpoint = cli.scenes().resolve_scene("protected-campus").select_endpoint()
        assert endpoint is not None
        opts = SceneAccessSessionOptions(transport_kind=transport_kind, clock=lambda: _FIXTURE_CLOCK)
        with cli.scenes().acquire_access_session(endpoint, opts) as session:
            session.fetch_nested(endpoint.url, out_of_scope_target)
            session.fetch("https://maps.example.test/scenes/protected-campus/redirect-out")

    nested_req, hop1, hop2 = requests_seen[2], requests_seen[3], requests_seen[4]
    if transport_kind == "header":
        assert hop1.headers.get("X-Honua-Token") == _SECRET_TOKEN
    else:
        assert hop1.url.params.get("token") == _SECRET_TOKEN

    for req in (nested_req, hop2):
        assert {"x-honua-token", "x-api-key", "authorization"}.isdisjoint({k.lower() for k in req.headers})
        assert "token" not in req.url.params and _SECRET_TOKEN not in str(req.url)


@pytest.mark.parametrize("transport_kind", ["header", "query"])
def test_in_scope_redirect_strips_and_reattaches_and_refuses_userinfo(transport_kind: str) -> None:
    protected_res = _load_contract("scene-resolve-protected.v1.json")
    envelope = _envelope()
    seen_hops: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/scenes/protected-campus/resolve":
            return httpx.Response(200, json=protected_res)
        if request.url.path == "/scenes/protected-campus/access-envelope":
            return httpx.Response(200, json=envelope)
        seen_hops.append(request)
        if request.url.path == "/scenes/protected-campus/tiles/old.b3dm":
            return httpx.Response(302, headers={"Location": "v2/new.b3dm"})
        if request.url.path == "/scenes/protected-campus/tiles/userinfo-redirect":
            return httpx.Response(302, headers={"Location": "https://user:pass@maps.example.test/scenes/protected-campus/a"})
        return httpx.Response(200, content=b"reattached-tile")

    with HonuaClient("https://maps.example.test", transport=httpx.MockTransport(handler)) as client:
        res = client.scenes().resolve_scene("protected-campus")
        opts = SceneAccessSessionOptions(transport_kind=transport_kind, clock=lambda: _FIXTURE_CLOCK)
        with client.scenes().acquire_access_session(res, opts) as session:
            assert session.fetch("https://maps.example.test/scenes/protected-campus/tiles/old.b3dm").content == b"reattached-tile"
            with pytest.raises(HonuaSceneError, match="user-info"):
                session.fetch("https://user:pass@maps.example.test/scenes/protected-campus/tiles/0.b3dm")
            with pytest.raises(HonuaSceneError, match="user-info"):
                session.fetch("https://maps.example.test/scenes/protected-campus/tiles/userinfo-redirect")

    assert len(seen_hops) == 3 and seen_hops[1].url.path == "/scenes/protected-campus/tiles/v2/new.b3dm"
    if transport_kind == "header":
        assert seen_hops[1].headers.get("X-Honua-Token") == _SECRET_TOKEN
    else:
        assert seen_hops[1].url.params.get("token") == _SECRET_TOKEN


@pytest.mark.anyio
async def test_empty_asset_scopes_fail_closed_async() -> None:
    protected_res = _load_contract("scene-resolve-protected.v1.json")
    seen_reqs: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/scenes/protected-campus/resolve":
            return httpx.Response(200, json=protected_res)
        if request.url.path == "/scenes/protected-campus/access-envelope":
            return httpx.Response(200, json=_envelope(overrides={"assetScopes": None}))
        seen_reqs.append(request)
        return httpx.Response(200, content=b"uncredentialed")

    async with AsyncHonuaClient("https://maps.example.test", transport=httpx.MockTransport(handler)) as client:
        res = await client.scenes().resolve_scene("protected-campus")
        async with await client.scenes().acquire_access_session(res, SceneAccessSessionOptions(clock=lambda: _FIXTURE_CLOCK)) as sess:
            assert sess.asset_scopes == ()
            assert sess.is_in_scope("https://maps.example.test/scenes/protected-campus/tileset.json") is False
            await sess.fetch("https://maps.example.test/scenes/protected-campus/tileset.json")

    assert len(seen_reqs) == 1
    assert "x-honua-token" not in {k.lower() for k in seen_reqs[0].headers} and "token" not in seen_reqs[0].url.params


def _redaction_handler(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/api/scenes/protected-campus/resolve":
        return httpx.Response(200, json=_load_contract("scene-resolve-protected.v1.json"))
    if request.url.path == "/scenes/protected-campus/access-envelope":
        return httpx.Response(200, json=_envelope())
    if request.url.path == "/scenes/protected-campus/error-401":
        return httpx.Response(
            401,
            json={"error": f"Token {_SECRET_TOKEN} rejected for {request.url}"},
            headers={"X-Honua-Token": _SECRET_TOKEN, "Set-Cookie": "auth=secret"},
        )
    if request.url.path == "/scenes/protected-campus/error-429":
        return httpx.Response(429, json={"message": f"Rate limited {_SECRET_TOKEN}"}, headers={"Retry-After": "5"})
    if request.url.path == "/scenes/protected-campus/error-500":
        return httpx.Response(500, text=f"Server exploded with {_SECRET_TOKEN}")
    if request.url.path == "/scenes/protected-campus/timeout":
        raise httpx.ReadTimeout(f"Timed out fetching {request.url}", request=request)
    if request.url.path == "/scenes/protected-campus/transport":
        raise httpx.ConnectError(f"Connect failed for {request.url}", request=request)
    return httpx.Response(200, content=b"ok")


def test_session_non_serializable_redacted_and_cache_safe(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        with HonuaClient("https://maps.example.test", api_key=_HOST_API_KEY, transport=httpx.MockTransport(_redaction_handler)) as cli:
            res = cli.scenes().resolve_scene("protected-campus")
            res_json = json.dumps(dataclasses.asdict(res), default=str)
            assert _SECRET_TOKEN not in res_json and "token=" not in res_json
            opts = SceneAccessSessionOptions(transport_kind="query", clock=lambda: _FIXTURE_CLOCK)
            with cli.scenes().acquire_access_session(res, opts) as session:
                assert not dataclasses.is_dataclass(session) and not hasattr(session, "token")
                assert _SECRET_TOKEN not in repr(session) and _SECRET_TOKEN not in str(session) and "[REDACTED]" in repr(session)
                for fn in (json.dumps, pickle.dumps, copy.copy, copy.deepcopy, dataclasses.asdict):
                    with pytest.raises(TypeError):
                        fn(session)
                assert session.fetch("https://maps.example.test/scenes/protected-campus/tiles/0.b3dm").content == b"ok"
                cache_key = session.canonical_cache_key(
                    f"https://maps.example.test/scenes/protected-campus/tiles/0.b3dm?token={_SECRET_TOKEN}&v=1"
                )
                assert cache_key == "https://maps.example.test/scenes/protected-campus/tiles/0.b3dm?v=1"

    assert all(_SECRET_TOKEN not in r.getMessage() and "token=" not in r.getMessage() for r in caplog.records)


def _assert_scrubbed_traceback(exc: BaseException) -> None:
    formatted = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    assert _SECRET_TOKEN not in formatted
    assert "During handling of the above exception" not in formatted
    assert exc.__cause__ is None and exc.__suppress_context__ is True


def test_exceptions_scrub_tokens_and_substituted_query_urls() -> None:
    with HonuaClient("https://maps.example.test", transport=httpx.MockTransport(_redaction_handler)) as client:
        res = client.scenes().resolve_scene("protected-campus")
        opts = SceneAccessSessionOptions(transport_kind="query", clock=lambda: _FIXTURE_CLOCK)
        with client.scenes().acquire_access_session(res, opts) as session:
            with pytest.raises(HonuaAuthError) as auth_err:
                session.fetch("https://maps.example.test/scenes/protected-campus/error-401")
            assert _SECRET_TOKEN not in str(auth_err.value) and _SECRET_TOKEN not in json.dumps(auth_err.value.body)
            assert "x-honua-token" not in {k.lower() for k in auth_err.value.headers}

            with pytest.raises(HonuaRateLimitError) as rl_err:
                session.fetch("https://maps.example.test/scenes/protected-campus/error-429")
            assert _SECRET_TOKEN not in str(rl_err.value) and rl_err.value.retry_after == pytest.approx(5.0)

            with pytest.raises(HonuaHttpError) as http_err:
                session.fetch("https://maps.example.test/scenes/protected-campus/error-500")
            assert _SECRET_TOKEN not in str(http_err.value) and _SECRET_TOKEN not in str(http_err.value.body)

            with pytest.raises(HonuaTimeoutError) as to_err:
                session.fetch("https://maps.example.test/scenes/protected-campus/timeout")
            assert _SECRET_TOKEN not in str(to_err.value) and _SECRET_TOKEN not in str(getattr(to_err.value, "url", ""))
            _assert_scrubbed_traceback(to_err.value)

            with pytest.raises(HonuaTransportError) as tr_err:
                session.fetch("https://maps.example.test/scenes/protected-campus/transport")
            assert _SECRET_TOKEN not in str(tr_err.value)
            _assert_scrubbed_traceback(tr_err.value)


@pytest.mark.anyio
async def test_async_query_session_logs_and_tracebacks_never_leak_token(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        async with AsyncHonuaClient("https://maps.example.test", transport=httpx.MockTransport(_redaction_handler)) as cli:
            res = await cli.scenes().resolve_scene("protected-campus")
            opts = SceneAccessSessionOptions(transport_kind="query", clock=lambda: _FIXTURE_CLOCK)
            async with await cli.scenes().acquire_access_session(res, opts) as session:
                assert (await session.fetch("https://maps.example.test/scenes/protected-campus/tiles/0.b3dm")).content == b"ok"
                with pytest.raises(HonuaTimeoutError) as to_err:
                    await session.fetch("https://maps.example.test/scenes/protected-campus/timeout")
                _assert_scrubbed_traceback(to_err.value)
                with pytest.raises(HonuaTransportError) as tr_err:
                    await session.fetch("https://maps.example.test/scenes/protected-campus/transport")
                _assert_scrubbed_traceback(tr_err.value)

    assert all(_SECRET_TOKEN not in r.getMessage() and "token=" not in r.getMessage() for r in caplog.records)


def test_offline_package_and_helpers_strip_sensitive_data() -> None:
    leaky_metadata = {
        "id": "downtown-buildings",
        "name": "Downtown Buildings",
        "token": _SECRET_TOKEN,
        "tileset": {
            "url": f"https://maps.example.test/scenes/downtown-buildings/tileset.json?token={_SECRET_TOKEN}",
            "headers": {"X-Honua-Token": _SECRET_TOKEN, "Authorization": "Bearer secret", "X-Safe": "keep"},
        },
        "bounds": {"west": -157.87, "south": 21.29, "east": -157.84, "north": 21.32},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/scenes/downtown-buildings":
            return httpx.Response(200, json=leaky_metadata)
        return httpx.Response(200, json={"asset": {"version": "1.1"}, "root": {"geometricError": 0}})

    with HonuaClient("https://maps.example.test", transport=httpx.MockTransport(handler)) as client:
        pkg = client.scenes().build_offline_package("downtown-buildings", edition_gate="community", created_at_utc=_FIXTURE_CLOCK)

    metadata_asset = pkg.asset_for("scene-metadata")
    assert metadata_asset is not None
    metadata_text = metadata_asset.content.decode("utf-8")
    assert _SECRET_TOKEN not in metadata_text and "Authorization" not in metadata_text and "X-Safe" in metadata_text

    resolved = resolve_nested_scene_url(f"https://maps.example.test/scenes/a/tileset.json?token={_SECRET_TOKEN}", "tiles/0.b3dm")
    assert resolved == "https://maps.example.test/scenes/a/tiles/0.b3dm"
    with pytest.raises(ValueError, match="control characters"):
        resolve_nested_scene_url("https://maps.example.test/scenes/a/tileset.json", "tiles/\r\n0.b3dm")
    with pytest.raises(ValueError, match="href is required"):
        HonuaSceneAccessSessionAffordance(href=" ", method="POST")
    with pytest.raises(ValueError, match="method is required"):
        HonuaSceneAccessSessionAffordance(href="https://maps.example.test/x", method=" ")
    with pytest.raises(ValueError, match="user-info"):
        HonuaSceneAccessSessionAffordance(href="https://u:p@maps.example.test/x", method="POST")
    with pytest.raises(ValueError, match="credentials"):
        HonuaSceneAccessSessionAffordance(href="https://maps.example.test/x?token=abc", method="POST")
    with pytest.raises(ValueError, match="base URL"):
        resolve_nested_scene_url(" ", "tiles/0.b3dm")
    with pytest.raises(ValueError, match="asset URI"):
        resolve_nested_scene_url("https://maps.example.test/tileset.json", " ")

    no_slash = (HonuaSceneAssetScope(scheme="https", host="maps.example.test", port=443, path_prefix="/scenes/a"),)
    assert is_url_in_asset_scope("https://maps.example.test/scenes/a", no_slash) is True
    assert is_url_in_asset_scope("https://maps.example.test/scenes/a-evil", no_slash) is False
    root_scope = (HonuaSceneAssetScope(scheme="http", host="maps.example.test", port=80, path_prefix="/"),)
    assert is_url_in_asset_scope("http://maps.example.test/any", root_scope) is True


def test_scene_contract_evidence_script_emits_non_promoting_receipt(tmp_path: Path) -> None:
    script_path = Path(__file__).resolve().parents[1] / "scripts" / "scene_contract_evidence.py"
    spec = importlib.util.spec_from_file_location("scene_contract_evidence", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    out_file = tmp_path / "evidence.json"
    assert module.main(["--output", str(out_file)]) == 0
    raw = out_file.read_text(encoding="utf-8")
    assert module._SYNTHETIC_CHECK_SECRET not in raw
    evidence = json.loads(raw)
    assert evidence["promoting"] is False
    assert evidence["targetCoordinatingIssue"] == "honua-io/honua-server#3381"
    assert evidence["sdkPackage"]["name"] == "honua-sdk"
    assert evidence["serverSource"]["fixtureRevision"] == _load_contract("MANIFEST.json")["fixtureRevision"]
    assert evidence["runtime"]["httpxVersion"] == httpx.__version__
    assert evidence["grpcDelivery"]["exposed"] is False
    assert all(evidence["checks"].values())


def test_protected_session_transmits_canonical_url_and_blocks_dot_and_double_encoded_paths() -> None:
    protected_res = _load_contract("scene-resolve-protected.v1.json")
    envelope = _envelope()
    seen_urls: list[str] = []
    seen_auth: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/scenes/protected-campus/resolve":
            return httpx.Response(200, json=protected_res)
        if request.url.path == "/scenes/protected-campus/access-envelope":
            return httpx.Response(200, json=envelope)
        seen_urls.append(str(request.url))
        seen_auth.append(request.headers.get("X-Honua-Token"))
        return httpx.Response(200, content=b"ok")

    with HonuaClient("https://maps.example.test", transport=httpx.MockTransport(handler)) as client:
        res = client.scenes().resolve_scene("protected-campus")
        opts = SceneAccessSessionOptions(clock=lambda: _FIXTURE_CLOCK)
        with client.scenes().acquire_access_session(res, opts) as session:
            session.fetch("https://MAPS.EXAMPLE.TEST:443/scenes/protected-campus//tiles/0.b3dm?v=1#frag")
            session.fetch("https://maps.example.test/scenes/protected-campus/%252e%252e/tiles/0.b3dm")
            session.fetch("https://maps.example.test/scenes/protected-campus/sub/../tiles/0.b3dm")
            with httpx.Client(transport=httpx.MockTransport(handler), event_hooks={"request": [session.request_hook]}) as raw:
                raw.get("https://MAPS.EXAMPLE.TEST:443/scenes/protected-campus//tiles/1.b3dm")

    assert seen_urls[0] == "https://maps.example.test/scenes/protected-campus/tiles/0.b3dm?v=1"
    assert seen_auth[0] == _SECRET_TOKEN
    assert seen_auth[1] is None
    assert seen_auth[2] is None
    assert seen_urls[3] == "https://maps.example.test/scenes/protected-campus/tiles/1.b3dm"
    assert seen_auth[3] == _SECRET_TOKEN


def test_canonical_scene_url_preserves_idna2008_host_identity() -> None:
    from honua_sdk.protocols._scene_scope import canonicalize_scene_request_url

    assert canonicalize_scene_request_url("https://fa\u00df.de/scenes/a/tileset.json") == (
        "https://xn--fa-hia.de/scenes/a/tileset.json"
    )


def _public_redirect_handler(seen_urls: list[str]) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        if request.url.path == "/scenes/public/downgrade":
            return httpx.Response(302, headers={"Location": "http://maps.example.test/scenes/public/final.json"})
        if request.url.path == "/scenes/public/bad-hop":
            return httpx.Response(302, headers={"Location": "https://maps.example.test/scenes/public/%252e%252e/x"})
        if request.url.path == "/scenes/public/canon-hop":
            return httpx.Response(302, headers={"Location": "https://MAPS.EXAMPLE.TEST:443/scenes/public//ok.json"})
        return httpx.Response(200, json={"ok": True})

    return handler


def test_public_scene_fetch_rejects_encoded_traversal_and_https_to_http_downgrade_sync() -> None:
    from honua_sdk.protocols import HonuaSceneEndpoint

    seen_urls: list[str] = []
    transport = httpx.MockTransport(_public_redirect_handler(seen_urls))
    with HonuaClient("https://maps.example.test", transport=transport) as client:
        scenes = client.scenes()
        assert scenes.fetch_endpoint_json(
            HonuaSceneEndpoint(kind="3d-tiles", url="https://maps.example.test/scenes/public/canon-hop")
        ) == {"ok": True}
        assert seen_urls[-1] == "https://maps.example.test/scenes/public/ok.json"
        with pytest.raises(HonuaSceneError, match="downgrades HTTPS to HTTP"):
            scenes.fetch_endpoint_asset(
                HonuaSceneEndpoint(kind="3d-tiles", url="https://maps.example.test/scenes/public/downgrade")
            )
        for bad_url in (
            "https://maps.example.test/scenes/public/bad-hop",
            "https://maps.example.test/scenes/public/sub/../x",
        ):
            with pytest.raises(HonuaSceneError, match="Invalid or unsafe"):
                scenes.fetch_endpoint_asset(HonuaSceneEndpoint(kind="3d-tiles", url=bad_url))


@pytest.mark.anyio
async def test_public_scene_fetch_rejects_encoded_traversal_and_https_to_http_downgrade_async() -> None:
    from honua_sdk.protocols import HonuaSceneEndpoint

    transport = httpx.MockTransport(_public_redirect_handler([]))
    async with AsyncHonuaClient("https://maps.example.test", transport=transport) as aclient:
        ascenes = aclient.scenes()
        with pytest.raises(HonuaSceneError, match="downgrades HTTPS to HTTP"):
            await ascenes.fetch_endpoint_asset(
                HonuaSceneEndpoint(kind="3d-tiles", url="https://maps.example.test/scenes/public/downgrade")
            )
        with pytest.raises(HonuaSceneError, match="Invalid or unsafe"):
            await ascenes.fetch_endpoint_asset(
                HonuaSceneEndpoint(kind="3d-tiles", url="https://maps.example.test/scenes/public/bad-hop")
            )
