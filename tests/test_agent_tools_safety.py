"""Tests for AgentSafetyPolicy enforcement, confirmation, SSRF, and redaction."""

from __future__ import annotations

import pytest

from honua_sdk.agent_tools import (
    DEFAULT_MAX_FEATURES,
    DEFAULT_MAX_RESPONSE_BYTES,
    AgentSafetyPolicy,
    AgentSafetyViolation,
    ConfirmationRequest,
    SafetyViolationCode,
    ToolEffect,
    ToolSpec,
    redact_text,
    sanitize_data,
)

READ_SPEC = ToolSpec(
    name="honua_query_features",
    title="Query features",
    description="Read features.",
    effect=ToolEffect.READ,
    input_schema={"type": "object", "properties": {}, "additionalProperties": False},
)
MUTATE_SPEC = ToolSpec(
    name="honua_gp_execute",
    title="Execute GP",
    description="Run GP job.",
    effect=ToolEffect.JOB,
    mutating=True,
    input_schema={"type": "object", "properties": {}, "additionalProperties": False},
)


def test_default_policy_invariants_and_bounds_validation() -> None:
    policy = AgentSafetyPolicy()
    assert policy.allow_mutations is False
    assert policy.max_features == DEFAULT_MAX_FEATURES
    assert policy.max_response_bytes == DEFAULT_MAX_RESPONSE_BYTES
    assert policy.require_confirmation_for_mutations is True
    assert policy.allow_private_networks is False

    with pytest.raises(ValueError, match="max_features"):
        AgentSafetyPolicy(max_features=0)
    with pytest.raises(ValueError, match="max_response_bytes"):
        AgentSafetyPolicy(max_response_bytes=0)


def test_denylist_takes_precedence_and_allowlist_blocks_unlisted_tools() -> None:
    policy = AgentSafetyPolicy(
        allowed_tools=frozenset({"honua_query_features", "honua_list_services"}),
        denied_tools=frozenset({"honua_query_features"}),
    )
    assert policy.is_tool_permitted(READ_SPEC) is False
    with pytest.raises(AgentSafetyViolation) as denied_exc:
        policy.authorize(READ_SPEC, {})
    assert denied_exc.value.code == SafetyViolationCode.TOOL_DENIED.value

    narrow = AgentSafetyPolicy(allowed_tools=frozenset({"honua_list_services"}))
    with pytest.raises(AgentSafetyViolation) as unlisted_exc:
        narrow.authorize(READ_SPEC, {})
    assert unlisted_exc.value.code == SafetyViolationCode.TOOL_NOT_ALLOWED.value


def test_mutations_refused_by_default_and_require_confirmation() -> None:
    with pytest.raises(AgentSafetyViolation) as disabled_exc:
        AgentSafetyPolicy().authorize(MUTATE_SPEC, {"process_id": "geometry.buffer"})
    assert disabled_exc.value.code == SafetyViolationCode.MUTATION_DISABLED.value
    assert disabled_exc.value.guidance

    no_confirm_mechanism = AgentSafetyPolicy(allow_mutations=True)
    with pytest.raises(AgentSafetyViolation) as req_exc:
        no_confirm_mechanism.authorize(MUTATE_SPEC, {"process_id": "geometry.buffer"})
    assert req_exc.value.code == SafetyViolationCode.CONFIRMATION_REQUIRED.value

    bypass = AgentSafetyPolicy(allow_mutations=True, require_confirmation_for_mutations=False)
    assert bypass.authorize(MUTATE_SPEC, {"process_id": "geometry.buffer"}) == {"process_id": "geometry.buffer"}


def test_confirmation_callback_receives_sanitized_arguments_and_enforces_decision() -> None:
    seen: list[ConfirmationRequest] = []

    def approve(req: ConfirmationRequest) -> bool:
        seen.append(req)
        return req.tool_name == "honua_gp_execute"

    policy = AgentSafetyPolicy(allow_mutations=True, confirmation_callback=approve)
    cleaned = policy.authorize(
        MUTATE_SPEC,
        {"process_id": "geometry.buffer", "api_key": "secret-val", "confirmation_token": "tok-1"},
    )
    assert "confirmation_token" not in cleaned
    assert len(seen) == 1
    assert seen[0].confirmation_token == "tok-1"
    assert seen[0].arguments["api_key"] == "[REDACTED]"

    reject_policy = AgentSafetyPolicy(allow_mutations=True, confirmation_callback=lambda _req: False)
    with pytest.raises(AgentSafetyViolation) as rejected:
        reject_policy.authorize(MUTATE_SPEC, {"process_id": "geometry.buffer"})
    assert rejected.value.code == SafetyViolationCode.CONFIRMATION_REJECTED.value


def test_confirmation_token_matching_and_stripping() -> None:
    policy = AgentSafetyPolicy(allow_mutations=True, confirmation_token="approved-xyz")
    cleaned = policy.authorize(MUTATE_SPEC, {"process_id": "geometry.buffer", "confirmation_token": "approved-xyz"})
    assert cleaned == {"process_id": "geometry.buffer"}

    with pytest.raises(AgentSafetyViolation) as bad_tok:
        policy.authorize(MUTATE_SPEC, {"process_id": "geometry.buffer", "confirmation_token": "wrong"})
    assert bad_tok.value.code == SafetyViolationCode.CONFIRMATION_REJECTED.value

    with pytest.raises(AgentSafetyViolation) as missing_tok:
        policy.authorize(MUTATE_SPEC, {"process_id": "geometry.buffer"})
    assert missing_tok.value.code == SafetyViolationCode.CONFIRMATION_REJECTED.value


def test_limit_clamping_and_invalid_limit_rejection() -> None:
    policy = AgentSafetyPolicy(max_features=50)
    assert policy.authorize(READ_SPEC, {"limit": 200, "num": 10}) == {"limit": 50, "num": 10}

    for bad_limit in (0, -5, True, "50"):
        with pytest.raises(AgentSafetyViolation) as exc_info:
            policy.authorize(READ_SPEC, {"limit": bad_limit})
        assert exc_info.value.code == SafetyViolationCode.INVALID_ARGUMENT.value


def test_response_byte_budget_enforcement() -> None:
    policy = AgentSafetyPolicy(max_response_bytes=64)
    small = policy.enforce_response_budget("honua_list_services", {"services": []})
    assert small < 64

    with pytest.raises(AgentSafetyViolation) as exc_info:
        policy.enforce_response_budget("honua_query_features", {"blob": "x" * 100})
    assert exc_info.value.code == SafetyViolationCode.RESPONSE_TOO_LARGE.value
    assert exc_info.value.details["max_response_bytes"] == 64


@pytest.mark.parametrize(
    ("url", "expected_code"),
    [
        ("http://demo.honua.io", SafetyViolationCode.SSRF_BLOCKED.value),
        ("ftp://demo.honua.io", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://user:pass@demo.honua.io", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://@demo.honua.io", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://:@demo.honua.io", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://localhost:8443", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://127.0.0.1", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://2130706433", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://2852039166", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://0x7f000001", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://0xa9fea9fe", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://0x7f.0.0.1", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://0177.0.0.1", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://127.1", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://10.1", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://127\u30020\u30020\u30021", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://100.64.0.1", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://[::1]", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://[fe80::1%25eth0]", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://[64:ff9b::127.0.0.1]", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://[64:ff9b:1::1]", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://[2002:7f00:0001::1]", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://[::127.0.0.1]", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://[::ffff:0:127.0.0.1]", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://[::ffff:8.8.8.8]", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://[100::1]", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://10.0.0.5", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://192.168.1.20", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://169.254.169.254/latest/meta-data", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://[::ffff:169.254.169.254]/latest/meta-data", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://[::ffff:127.0.0.1]", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://metadata.google.internal", SafetyViolationCode.SSRF_BLOCKED.value),
        ("https://db.service.local", SafetyViolationCode.SSRF_BLOCKED.value),
        ("not-a-url", SafetyViolationCode.ORIGIN_NOT_ALLOWED.value),
    ],
)
def test_origin_ssrf_blocks_unsafe_targets(url: str, expected_code: str) -> None:
    policy = AgentSafetyPolicy()
    with pytest.raises(AgentSafetyViolation) as exc_info:
        policy.validate_origin(url, "honua_list_services")
    assert exc_info.value.code == expected_code


def test_origin_validation_allowlist_and_private_opt_in() -> None:
    policy = AgentSafetyPolicy(allowed_origins=frozenset({"https://demo.honua.io:443"}))
    assert policy.validate_origin("https://demo.honua.io/rest/services") == "https://demo.honua.io"

    with pytest.raises(AgentSafetyViolation) as wrong_origin:
        policy.validate_origin("https://other.example.com")
    assert wrong_origin.value.code == SafetyViolationCode.ORIGIN_NOT_ALLOWED.value

    local_dev = AgentSafetyPolicy(allow_private_networks=True)
    assert local_dev.validate_origin("http://127.0.0.1:8080/api") == "http://127.0.0.1:8080"


def test_sanitize_data_redacts_nested_sensitive_keys() -> None:
    raw = {
        "service": "maui-parcels",
        "author": "Honua GIS",
        "authority": "EPSG",
        "auth_schemes": ["apiKey"],
        "requires_authentication": True,
        "api_key": "live-key",
        "auth_header": "Bearer raw",
        "nested": {
            "authorization": "Bearer abc",
            "proxy_authorization": "Basic xyz",
            "dbConnectionString": "postgres://u:p@h/db",
            "safeField": "ok",
        },
        "items": [{"password": "pw", "id": 1}],
    }
    cleaned = sanitize_data(raw)
    assert cleaned == {
        "service": "maui-parcels",
        "author": "Honua GIS",
        "authority": "EPSG",
        "auth_schemes": ["apiKey"],
        "requires_authentication": True,
        "api_key": "[REDACTED]",
        "auth_header": "[REDACTED]",
        "nested": {
            "authorization": "[REDACTED]",
            "proxy_authorization": "[REDACTED]",
            "dbConnectionString": "[REDACTED]",
            "safeField": "ok",
        },
        "items": [{"password": "[REDACTED]", "id": 1}],
    }


def test_public_ip_literals_and_numeric_subdomains_remain_allowed() -> None:
    policy = AgentSafetyPolicy()
    assert policy.validate_origin("https://8.8.8.8/api") == "https://8.8.8.8"
    assert policy.validate_origin("https://[2606:4700:4700::1111]/api") == "https://[2606:4700:4700::1111]"
    assert policy.validate_origin("https://123.example.com/api") == "https://123.example.com"


def test_dns_resolver_hook_validates_resolved_ips_and_fails_closed() -> None:
    public_policy = AgentSafetyPolicy(dns_resolver=lambda _host: ["93.184.216.34", "2606:4700:4700::1111"])
    assert public_policy.validate_origin("https://demo.honua.io/rest") == "https://demo.honua.io"

    for bad_resolver in (
        lambda _host: ["93.184.216.34", "169.254.169.254"],
        lambda _host: ["64:ff9b::127.0.0.1"],
        lambda _host: ["2606:4700:4700::1111%eth0"],
        lambda _host: [],
        lambda _host: ["not-an-ip"],
    ):
        policy = AgentSafetyPolicy(dns_resolver=bad_resolver)
        with pytest.raises(AgentSafetyViolation) as exc_info:
            policy.validate_origin("https://rebind.example.com/rest", "honua_list_services")
        assert exc_info.value.code == SafetyViolationCode.SSRF_BLOCKED.value

    def _boom(_host: str) -> list[str]:
        raise OSError("dns failure")

    failing_policy = AgentSafetyPolicy(dns_resolver=_boom)
    with pytest.raises(AgentSafetyViolation) as dns_err:
        failing_policy.validate_origin("https://rebind.example.com/rest", "honua_list_services")
    assert dns_err.value.code == SafetyViolationCode.SSRF_BLOCKED.value


def test_sanitize_data_and_redact_text_scrub_embedded_credential_values() -> None:
    payload = {
        "url": "https://demo.honua.io/rest/query?f=json&token=tok-secret-1&api_key=key-secret-2&access_token=at-3",
        "header_dump": "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig",
        "basic_header": "Proxy-Authorization: Basic plainword",
        "basic_b64": "Rejected Basic dXNlcjpwYXNz== on upstream",
        "detail": "Connected to postgres://admin:supersecret@db.internal:5432/gis",
        "safe_desc": "Basic parcel map for Basic Map Layer",
        "safe_email_query": "https://demo.honua.io/items?contact=gis@honua.io",
        "list_vals": ["https://u:p@example.com/path?x-api-key=secret-x"],
    }
    cleaned = sanitize_data(payload)
    assert cleaned["url"] == (
        "https://demo.honua.io/rest/query?f=json&token=[REDACTED]&api_key=[REDACTED]&access_token=[REDACTED]"
    )
    assert cleaned["header_dump"] == "Authorization: Bearer [REDACTED]"
    assert cleaned["basic_header"] == "Proxy-Authorization: Basic [REDACTED]"
    assert cleaned["basic_b64"] == "Rejected Basic [REDACTED] on upstream"
    assert cleaned["detail"] == "Connected to postgres://[REDACTED]@db.internal:5432/gis"
    assert cleaned["safe_desc"] == "Basic parcel map for Basic Map Layer"
    assert cleaned["safe_email_query"] == "https://demo.honua.io/items?contact=gis@honua.io"
    assert cleaned["list_vals"] == ["https://[REDACTED]@example.com/path?x-api-key=[REDACTED]"]
    assert redact_text("Bearer tok_123") == "Bearer [REDACTED]"
    long_non_secret = "Basic " + ("a" * 30_000)
    assert redact_text(long_non_secret) == long_non_secret


_ORDINARY_ATTRIBUTES = {
    "OBJECTID": 7,
    "ROADSNAME": "Standard Bearer Way",
    "SECRETARY": "A. Clerk",
    "TOKENS": 12,
    "token_count": 3,
    "TOKEN": "tree",
    "NOTES": "password=none, see https://user:x@gis.example/?token=a",
}


@pytest.mark.parametrize(
    "document",
    [
        {"features": [{"id": "TOKEN", "attributes": _ORDINARY_ATTRIBUTES, "geometry": {"x": 1.0, "y": 2.0}}]},
        {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": _ORDINARY_ATTRIBUTES}]},
        {"results": {"output": {"type": "Feature", "properties": _ORDINARY_ATTRIBUTES}}},
    ],
    ids=["geoservices", "geojson-collection", "geojson-feature"],
)
def test_feature_attributes_are_returned_unchanged(document: dict[str, object]) -> None:
    assert sanitize_data(document) == document


def test_rows_and_ordinary_text_outside_features_are_returned_unchanged() -> None:
    rows = [{"ROADSNAME": "Standard Bearer Way", "SECRETARY": "A. Clerk", "TOKENS": 12, "token_count": 3}]
    assert sanitize_data(rows) == rows


def test_credentials_beside_feature_attributes_are_masked() -> None:
    document = {"features": [{"attributes": {"TOKEN": "tree"}, "token": "abc"}], "url": "https://gis.example/?token=abc"}
    assert sanitize_data(document) == {
        "features": [{"attributes": {"TOKEN": "tree"}, "token": "[REDACTED]"}],
        "url": "https://gis.example/?token=[REDACTED]",
    }
