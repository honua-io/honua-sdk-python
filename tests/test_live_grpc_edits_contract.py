"""Unit tests for live gRPC edit conformance wiring and fail-closed config."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import importlib.util
from pathlib import Path
import sys

import grpc
import pytest

from honua_sdk.grpc._generated.geospatial.v1 import feature_service_pb2 as pb2
from honua_sdk.grpc._generated.geospatial.v1 import feature_service_pb2_grpc as service

_MODULE_PATH = Path(__file__).resolve().parent / "conformance" / "test_live_grpc_edits.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("live_grpc_edits_under_test", _MODULE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(spec.name, None)
    return module


_ENV_KEYS = (
    "HONUA_GRPC_EDIT_TARGET",
    "HONUA_GRPC_EDIT_SERVICE",
    "HONUA_GRPC_EDIT_LAYER_ID",
    "HONUA_GRPC_EDIT_LAYER",
    "HONUA_GRPC_EDIT_API_KEY",
    "HONUA_GRPC_TARGET",
    "HONUA_SERVICE_ID",
    "HONUA_LAYER_ID",
    "HONUA_API_KEY",
    "HONUA_GRPC_USE_TLS",
    "HONUA_CERTIFICATION_TIER",
)


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in _ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def test_module_has_integration_and_conformance_markers() -> None:
    module = _load_module()
    marker_names = {mark.name for mark in module.pytestmark}
    assert {"integration", "conformance"} <= marker_names


def test_config_returns_none_when_unconfigured_outside_release(clean_env: None) -> None:
    module = _load_module()
    assert module.load_grpc_edit_config() is None
    with pytest.raises(pytest.skip.Exception):
        module.test_native_edit_roundtrip()


def test_roundtrip_fails_closed_on_incomplete_release_config(
    clean_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _load_module()
    monkeypatch.setenv("HONUA_CERTIFICATION_TIER", "release")
    with pytest.raises(pytest.fail.Exception, match="missing gRPC edit configuration"):
        module.test_native_edit_roundtrip()


def test_config_falls_back_to_conformance_env_vars_and_defaults_tls_true(
    clean_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _load_module()
    monkeypatch.setenv("HONUA_GRPC_TARGET", "localhost:5001")
    monkeypatch.setenv("HONUA_SERVICE_ID", "test_service")
    monkeypatch.setenv("HONUA_LAYER_ID", "2")
    monkeypatch.setenv("HONUA_API_KEY", "test-key")

    config = module.load_grpc_edit_config()
    assert config == module.GrpcEditConfig(
        target="localhost:5001",
        service="test_service",
        layer=2,
        api_key="test-key",
        use_tls=True,
    )


def test_config_prefers_edit_specific_env_vars_and_supports_legacy_layer_name(
    clean_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _load_module()
    monkeypatch.setenv("HONUA_GRPC_TARGET", "localhost:5001")
    monkeypatch.setenv("HONUA_GRPC_EDIT_TARGET", "127.0.0.1:6001")
    monkeypatch.setenv("HONUA_SERVICE_ID", "fallback_service")
    monkeypatch.setenv("HONUA_GRPC_EDIT_SERVICE", "edit_service")
    monkeypatch.setenv("HONUA_LAYER_ID", "0")
    monkeypatch.setenv("HONUA_GRPC_EDIT_LAYER", "4")
    monkeypatch.setenv("HONUA_API_KEY", "fallback-key")
    monkeypatch.setenv("HONUA_GRPC_EDIT_API_KEY", "edit-key")
    monkeypatch.setenv("HONUA_GRPC_USE_TLS", "false")

    config = module.load_grpc_edit_config()
    assert config == module.GrpcEditConfig(
        target="127.0.0.1:6001",
        service="edit_service",
        layer=4,
        api_key="edit-key",
        use_tls=False,
    )

    monkeypatch.setenv("HONUA_GRPC_EDIT_LAYER_ID", "7")
    assert module.load_grpc_edit_config().layer == 7


@pytest.mark.parametrize(
    "env_vars",
    [
        {"HONUA_CERTIFICATION_TIER": "release"},
        {"HONUA_GRPC_TARGET": "localhost:5001"},
        {"HONUA_GRPC_TARGET": "localhost:5001", "HONUA_SERVICE_ID": "test_service"},
        {"HONUA_GRPC_EDIT_TARGET": "localhost:5001", "HONUA_GRPC_EDIT_SERVICE": "test_service"},
    ],
)
def test_config_fails_closed_when_release_or_grpc_target_is_configured_incompletely(
    clean_env: None, monkeypatch: pytest.MonkeyPatch, env_vars: dict[str, str]
) -> None:
    module = _load_module()
    for key, value in env_vars.items():
        monkeypatch.setenv(key, value)
    with pytest.raises(ValueError, match="missing gRPC edit configuration"):
        module.load_grpc_edit_config()


def test_config_refuses_plaintext_for_non_loopback_target(
    clean_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _load_module()
    monkeypatch.setenv("HONUA_GRPC_EDIT_TARGET", "staging.honua.io:5001")
    monkeypatch.setenv("HONUA_GRPC_EDIT_SERVICE", "test_service")
    monkeypatch.setenv("HONUA_GRPC_EDIT_API_KEY", "secret-key")
    monkeypatch.setenv("HONUA_GRPC_USE_TLS", "false")
    with pytest.raises(ValueError, match="non-loopback"):
        module.load_grpc_edit_config()


def test_config_accepts_dns_scheme_loopback_plaintext_target(
    clean_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _load_module()
    monkeypatch.setenv("HONUA_GRPC_EDIT_TARGET", "dns:///localhost:5001")
    monkeypatch.setenv("HONUA_GRPC_EDIT_SERVICE", "test_service")
    monkeypatch.setenv("HONUA_GRPC_EDIT_API_KEY", "secret-key")
    monkeypatch.setenv("HONUA_GRPC_USE_TLS", "false")
    config = module.load_grpc_edit_config()
    assert config is not None and config.target == "dns:///localhost:5001" and not config.use_tls


@pytest.mark.parametrize("raw_tls", ["maybe", "tls", "2"])
def test_config_rejects_invalid_use_tls_value(
    clean_env: None, monkeypatch: pytest.MonkeyPatch, raw_tls: str
) -> None:
    module = _load_module()
    monkeypatch.setenv("HONUA_GRPC_EDIT_TARGET", "localhost:5001")
    monkeypatch.setenv("HONUA_GRPC_EDIT_SERVICE", "test_service")
    monkeypatch.setenv("HONUA_GRPC_EDIT_API_KEY", "secret-key")
    monkeypatch.setenv("HONUA_GRPC_USE_TLS", raw_tls)
    with pytest.raises(ValueError, match="HONUA_GRPC_USE_TLS"):
        module.load_grpc_edit_config()


def test_native_edit_roundtrip_executes_against_local_plaintext_grpc_server(
    clean_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _load_module()
    seen: list[tuple[pb2.ApplyEditsRequest, dict[str, str]]] = []

    class LocalEdits(service.FeatureServiceServicer):
        def ApplyEdits(self, request, context):
            seen.append((request, dict(context.invocation_metadata())))
            response = pb2.ApplyEditsResponse()
            for _ in request.adds:
                response.add_results.add(object_id=101, success=True)
            for feature in request.updates:
                response.update_results.add(object_id=feature.id, success=True)
            for oid in request.deletes:
                response.delete_results.add(object_id=oid, success=True)
            return response

    server = grpc.server(ThreadPoolExecutor(max_workers=2))
    service.add_FeatureServiceServicer_to_server(LocalEdits(), server)
    port = server.add_insecure_port("127.0.0.1:0")
    server.start()
    try:
        monkeypatch.setenv("HONUA_GRPC_EDIT_TARGET", f"localhost:{port}")
        monkeypatch.setenv("HONUA_GRPC_EDIT_SERVICE", "test_service")
        monkeypatch.setenv("HONUA_GRPC_EDIT_LAYER_ID", "0")
        monkeypatch.setenv("HONUA_GRPC_EDIT_API_KEY", "ClientCompatAdmin123!")
        monkeypatch.setenv("HONUA_GRPC_USE_TLS", "false")

        module.test_native_edit_roundtrip()
    finally:
        server.stop(0).wait()

    assert len(seen) == 3
    add_req, add_meta = seen[0]
    update_req, _ = seen[1]
    delete_req, _ = seen[2]
    assert add_req.service_id == "test_service" and add_req.layer_id == 0
    assert add_meta["x-api-key"] == "ClientCompatAdmin123!"
    assert add_req.adds[0].attributes["name"].string_value == "SDK native edit smoke"
    assert update_req.updates[0].id == 101
    assert update_req.updates[0].attributes["name"].string_value == "SDK native edit updated"
    assert list(delete_req.deletes) == [101]
