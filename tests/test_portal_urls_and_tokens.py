"""Strict httpx mock tests for Portal URL normalization, token issuance, and error envelopes."""

from __future__ import annotations

from datetime import UTC, datetime
from urllib.parse import parse_qs

import httpx
import pytest

from honua_sdk import (
    HonuaAuthError,
    HonuaError,
    HonuaHttpError,
    HonuaRateLimitError,
)
from honua_sdk.compat import (
    HonuaPortalClient,
    PortalClientConfig,
    PortalRequestOptions,
    PortalSearchOptions,
    PortalTokenOptions,
    normalize_portal_url,
    resolve_feature_service_url,
)
from tests._portal_test_helpers import HandlerFn, json_response, record_transport


@pytest.mark.parametrize(
    ("raw_url", "expected_sharing", "expected_root"),
    [
        ("https://honua.example", "https://honua.example/sharing/rest", "https://honua.example"),
        ("https://honua.example///", "https://honua.example/sharing/rest", "https://honua.example"),
        ("https://honua.example/sharing/rest", "https://honua.example/sharing/rest", "https://honua.example"),
        ("https://honua.example/SHARING/REST///", "https://honua.example/sharing/rest", "https://honua.example"),
        ("https://honua.example/gis", "https://honua.example/gis/sharing/rest", "https://honua.example/gis"),
        (
            "https://honua.example/gis/sharing/rest/",
            "https://honua.example/gis/sharing/rest",
            "https://honua.example/gis",
        ),
        ("http://localhost:8080/sharing/rest", "http://localhost:8080/sharing/rest", "http://localhost:8080"),
    ],
)
def test_normalize_portal_url_accepts_root_and_sharing_rest(
    raw_url: str,
    expected_sharing: str,
    expected_root: str,
) -> None:
    assert normalize_portal_url(raw_url) == expected_sharing
    with HonuaPortalClient(raw_url) as portal:
        assert portal.sharing_rest_url == expected_sharing
        assert portal.root_url == expected_root


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "   ",
        "ftp://honua.example",
        "/sharing/rest",
        "https://user:pass@honua.example",
        "https://honua.example/sharing/rest?f=json",
        "https://honua.example/sharing/rest#frag",
        "https://honua.example/\x00bad",
        "https://honua.example:notaport",
        "https://honua.example:0",
    ],
)
def test_normalize_portal_url_rejects_unsafe_inputs(bad_url: str) -> None:
    with pytest.raises(ValueError):
        normalize_portal_url(bad_url)


def test_resolve_feature_service_url_variants() -> None:
    root = resolve_feature_service_url("https://honua.example/rest/services/roads/FeatureServer///")
    assert (root.base_url, root.service_id, root.layer_id) == ("https://honua.example", "roads", None)
    assert root.service_url == "https://honua.example/rest/services/roads/FeatureServer"

    folder = resolve_feature_service_url("https://honua.example/rest/services/Hosted/Roads/FeatureServer/3")
    assert (folder.base_url, folder.service_id, folder.layer_id) == ("https://honua.example", "Hosted/Roads", 3)
    assert folder.service_url == "https://honua.example/rest/services/Hosted/Roads/FeatureServer"

    subpath = resolve_feature_service_url("https://honua.example/gis/rest/services/roads/FeatureServer")
    assert (subpath.base_url, subpath.service_id) == ("https://honua.example/gis", "roads")

    relative = resolve_feature_service_url("/rest/services/roads/FeatureServer", portal_root_url="https://honua.example")
    assert relative.service_url == "https://honua.example/rest/services/roads/FeatureServer"


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "/rest/services/roads/FeatureServer",
        "https://honua.example/rest/services/roads/MapServer",
        "https://u:p@honua.example/rest/services/roads/FeatureServer",
        "https://honua.example/rest/services/roads/FeatureServer?token=x",
        "https://honua.example/rest/services/roads/FeatureServer#top",
        "ftp://honua.example/rest/services/roads/FeatureServer",
    ],
)
def test_resolve_feature_service_url_rejects_invalid_targets(bad_url: str) -> None:
    with pytest.raises(ValueError):
        resolve_feature_service_url(bad_url)


def test_sync_generate_token_preserves_unix_ms_and_form_encoding() -> None:
    expires_ms = 1_800_000_000_123

    def handle_token(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert "application/x-www-form-urlencoded" in request.headers["content-type"]
        form = parse_qs(request.content.decode("utf-8"))
        assert form == {
            "username": ["alice"],
            "password": ["s3cret"],
            "client": ["requestip"],
            "expiration": ["60"],
            "f": ["json"],
        }
        return json_response({"token": "tok-live-1", "expires": expires_ms, "ssl": True})

    recorded, transport = record_transport({"/sharing/rest/generateToken": handle_token})
    with HonuaPortalClient("https://honua.example/sharing/rest", config=PortalClientConfig(transport=transport)) as portal:
        cred = portal.generate_token("alice", "s3cret", options=PortalTokenOptions(expiration_minutes=60))
        assert cred.token == "tok-live-1"
        assert cred.expires == expires_ms
        assert cred.expires_at_ms == expires_ms
        assert cred.expires_at == datetime.fromtimestamp(expires_ms / 1000.0, tz=UTC)
        assert cred.ssl is True
        assert "tok-live-1" not in repr(cred)
        assert cred.to_bearer_token().expires_at == cred.expires_at
        assert portal.token == "tok-live-1"
        assert portal.credential == cred
    assert str(recorded[0].url) == "https://honua.example/sharing/rest/generateToken"


def test_generate_token_referer_defaults_and_explicit_referer() -> None:
    seen_forms: list[dict[str, list[str]]] = []

    def handle_token(request: httpx.Request) -> httpx.Response:
        seen_forms.append(parse_qs(request.content.decode("utf-8")))
        return json_response({"token": "tok-ref", "expires": 1_800_000_000_000, "ssl": True})

    _, transport = record_transport({"/sharing/rest/generateToken": handle_token})
    with HonuaPortalClient("https://honua.example/gis", config=PortalClientConfig(transport=transport)) as portal:
        portal.generate_token("alice", "pw", options=PortalTokenOptions(client="referer"))
        portal.generate_token("alice", "pw", options=PortalTokenOptions(referer="https://app.example"))
        portal.generate_token("alice", "pw", options=PortalTokenOptions(client="requestip", referer="https://app.example"))

    assert (seen_forms[0]["client"], seen_forms[0]["referer"]) == (["referer"], ["https://honua.example"])
    assert (seen_forms[1]["client"], seen_forms[1]["referer"]) == (["referer"], ["https://app.example"])
    assert (seen_forms[2]["client"], seen_forms[2]["referer"]) == (["requestip"], ["https://app.example"])


def test_generate_token_validation_and_malformed_payloads() -> None:
    _, bad_token_transport = record_transport(
        {"/sharing/rest/generateToken": lambda _: json_response({"expires": 1_800_000_000_000})}
    )
    _, bad_exp_transport = record_transport(
        {"/sharing/rest/generateToken": lambda _: json_response({"token": "ok", "expires": "bad"})}
    )

    with HonuaPortalClient("https://honua.example", config=PortalClientConfig(transport=bad_token_transport)) as portal:
        with pytest.raises(ValueError, match="username and password"):
            portal.generate_token("", "pw")
        with pytest.raises(ValueError, match="expiration_minutes"):
            portal.generate_token("u", "pw", options=PortalTokenOptions(expiration_minutes=0))
        with pytest.raises(HonuaError, match="non-empty token"):
            portal.generate_token("u", "pw")

    with HonuaPortalClient("https://honua.example", config=PortalClientConfig(transport=bad_exp_transport)) as portal:
        with pytest.raises(HonuaError, match="Unix-millisecond"):
            portal.generate_token("u", "pw")


def test_insecure_http_refused_for_credentials_unless_opted_in() -> None:
    with pytest.raises(ValueError, match="plain HTTP"):
        HonuaPortalClient("http://remote.example", token="secret")

    with HonuaPortalClient("http://remote.example") as portal:
        with pytest.raises(ValueError, match="plain HTTP"):
            portal.generate_token("alice", "pw")
        with pytest.raises(ValueError, match="plain HTTP"):
            portal.portal_self(request=PortalRequestOptions(token="per-call-secret"))
        with pytest.raises(ValueError, match="plain HTTP"):
            portal.search(PortalSearchOptions(q="roads", token="per-call-secret"))
        with pytest.raises(ValueError, match="plain HTTP"):
            portal.portal_self(request=PortalRequestOptions(extra_headers={"Authorization": "Bearer hdr"}))

    _, transport = record_transport(
        {"/sharing/rest/generateToken": lambda _: json_response({"token": "dev-tok", "expires": 1_800_000_000_000})}
    )
    with HonuaPortalClient("http://localhost:8080", config=PortalClientConfig(transport=transport)) as local_portal:
        assert local_portal.generate_token("alice", "pw").token == "dev-tok"

    with HonuaPortalClient(
        "http://remote.example",
        config=PortalClientConfig(transport=transport, allow_insecure_http=True),
    ) as opted_in:
        assert opted_in.generate_token("alice", "pw").token == "dev-tok"


def test_protocol_error_envelopes_and_http_errors() -> None:
    routes: dict[str, HandlerFn] = {
        "/sharing/rest/generateToken": lambda _: json_response(
            {"error": {"code": 400, "message": "Unable to generate token.", "details": []}}
        ),
        "/sharing/rest/content/items/missing": lambda _: json_response(
            {"error": {"code": 404, "message": "Item does not exist or is inaccessible."}}, status_code=404
        ),
        "/sharing/rest/content/items/expired": lambda _: json_response({"error": {"code": 498, "message": "Invalid token."}}),
        "/sharing/rest/content/items/throttled": lambda _: json_response({"error": {"code": 429, "message": "Rate limited."}}),
        "/sharing/rest/content/items/malformed": lambda _: json_response({"error": {"code": "ERR", "message": "Bad code"}}),
    }
    _, transport = record_transport(routes)
    with HonuaPortalClient("https://honua.example", config=PortalClientConfig(transport=transport)) as portal:
        with pytest.raises(HonuaHttpError, match="Unable to generate token.") as gen_exc:
            portal.generate_token("alice", "bad")
        assert (gen_exc.value.status_code, gen_exc.value.error_code) == (400, 400)
        with pytest.raises(HonuaHttpError) as not_found_exc:
            portal.item("missing")
        assert not_found_exc.value.status_code == 404
        with pytest.raises(HonuaAuthError) as auth_exc:
            portal.item("expired")
        assert (auth_exc.value.status_code, auth_exc.value.error_code) == (401, 498)
        with pytest.raises(HonuaRateLimitError):
            portal.item("throttled")
        with pytest.raises(HonuaHttpError, match="Bad code"):
            portal.item("malformed")
