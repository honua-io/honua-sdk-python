"""Contract tests for Stage 2 Batch 1 (PY-041, PY-047, PY-048, PY-057)."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from concurrent import futures
from typing import Any

import grpc
import httpx
import pytest

from honua_sdk import (
    AsyncHonuaClient,
    DataPlaneCapabilities,
    HonuaAuthError,
    HonuaClient,
    HonuaGrpcAuthError,
    HonuaGrpcError,
    HonuaGrpcNotFoundError,
    HonuaGrpcRateLimitError,
    HonuaGrpcTimeoutError,
    HonuaGrpcTransportError,
    HonuaHttpError,
    HonuaNotFoundError,
    HonuaRateLimitError,
    HonuaResponseError,
    HonuaTimeoutError,
    HonuaTransportError,
    Query,
    SourceDescriptor,
    SourceLocator,
    async_connect,
    connect,
)
from honua_sdk._grpc_pool import import_grpc_module
from honua_sdk._http import _build_http_error
from honua_sdk.geoprocessing import GeoprocessingJob, GeoprocessingTimeoutError
from honua_sdk.grpc import HonuaGrpcClient, QueryFeaturesRequest
from honua_sdk.grpc._client import DEFAULT_MAX_RECEIVE_MESSAGE_LENGTH, _grpc_error
from honua_sdk.grpc._generated.geospatial.v1 import feature_service_pb2 as messages
from honua_sdk.protocols.printing import PrintJobStatus, PrintJobTimeoutError


def _make_rpc_error(code: grpc.StatusCode, details: str) -> grpc.RpcError:
    class _FakeRpcError(grpc.RpcError):
        def code(self) -> grpc.StatusCode:
            return code

        def details(self) -> str:
            return details

        def initial_metadata(self) -> tuple[tuple[str, str], ...]:
            return (("x-request-id", "req-1"),)

        def trailing_metadata(self) -> tuple[tuple[str, str], ...]:
            return (("x-correlation-id", "corr-1"),)

    return _FakeRpcError()


# --- PY-057: shared exception taxonomy across HTTP, gRPC, GP, and printing ---


@pytest.mark.parametrize(
    "case",
    [
        (grpc.StatusCode.UNAUTHENTICATED, 401, HonuaAuthError, HonuaGrpcAuthError),
        (grpc.StatusCode.PERMISSION_DENIED, 403, HonuaAuthError, HonuaGrpcAuthError),
        (grpc.StatusCode.NOT_FOUND, 404, HonuaNotFoundError, HonuaGrpcNotFoundError),
        (grpc.StatusCode.RESOURCE_EXHAUSTED, 429, HonuaRateLimitError, HonuaGrpcRateLimitError),
    ],
)
def test_http_and_grpc_share_exception_classes(
    case: tuple[grpc.StatusCode, int, type[HonuaHttpError], type[HonuaGrpcError]],
) -> None:
    grpc_status, http_status, expected_base, expected_grpc = case
    http_err = _build_http_error(
        status_code=http_status,
        message="boom",
        body={},
        response=httpx.Response(http_status, json={}),
    )
    grpc_err = _grpc_error(_make_rpc_error(grpc_status, "boom"))

    assert isinstance(http_err, expected_base)
    assert isinstance(grpc_err, expected_base)
    assert isinstance(grpc_err, expected_grpc)
    assert isinstance(grpc_err, HonuaGrpcError)
    assert grpc_err.status_code == http_status
    assert grpc_err.code == grpc_status


def test_unavailable_and_all_timeouts_share_base_classes() -> None:
    unavail = _grpc_error(_make_rpc_error(grpc.StatusCode.UNAVAILABLE, "down"))
    deadline = _grpc_error(_make_rpc_error(grpc.StatusCode.DEADLINE_EXCEEDED, "slow"))
    gp_timeout = GeoprocessingTimeoutError(GeoprocessingJob(job_id="gp-1", status="running"))
    print_timeout = PrintJobTimeoutError(
        PrintJobStatus(job_id="pr-1", job_status="esriJobExecuting", messages=(), results=()),
        timeout=5.0,
    )

    assert isinstance(unavail, HonuaGrpcTransportError)
    assert isinstance(unavail, HonuaTransportError)
    for err in (deadline, gp_timeout, print_timeout):
        assert isinstance(err, HonuaTimeoutError)
        assert isinstance(err, TimeoutError)
    assert isinstance(deadline, HonuaGrpcTimeoutError)


# --- PY-041: gRPC message size limit, native path rejection, IPv6, missing extra ---


def test_native_grpc_rejects_url_path_and_non_positive_limit() -> None:
    with pytest.raises(ValueError, match="must not contain a path"):
        HonuaGrpcClient("127.0.0.1:50051/gis", insecure=True)
    with pytest.raises(ValueError, match="must be a host:port address"):
        HonuaGrpcClient("https://example.test/gis", insecure=True)
    with pytest.raises(ValueError, match="max_receive_message_length"):
        HonuaGrpcClient("127.0.0.1:50051", insecure=True, max_receive_message_length=0)


def test_grpc_receives_8mb_page_by_default_and_ipv6_loopback() -> None:
    assert DEFAULT_MAX_RECEIVE_MESSAGE_LENGTH >= 8 * 1024 * 1024

    big_payload = "x" * (8 * 1024 * 1024 + 1024)
    response_bytes = messages.QueryFeaturesResponse(
        count=1,
        object_id_field_name=big_payload,
    ).SerializeToString()

    class _BigHandler(grpc.GenericRpcHandler):
        def service(self, details: Any) -> Any:
            if details.method == "/geospatial.v1.FeatureService/QueryFeatures":
                return grpc.unary_unary_rpc_method_handler(lambda _req, _ctx: response_bytes)
            return None

    server = grpc.server(
        futures.ThreadPoolExecutor(max_workers=2),
        options=(("grpc.max_send_message_length", 16 * 1024 * 1024),),
    )
    server.add_generic_rpc_handlers((_BigHandler(),))
    try:
        port = server.add_insecure_port("[::1]:0")
        target = f"[::1]:{port}"
    except RuntimeError:
        port = server.add_insecure_port("127.0.0.1:0")
        target = f"127.0.0.1:{port}"
    server.start()
    try:
        with HonuaGrpcClient(target, insecure=True) as client:
            res = client.query_features(QueryFeaturesRequest(service_id="svc", layer_id=0))
            assert res.count == 1
    finally:
        server.stop(None).wait()


def test_missing_grpc_extra_names_install_command(monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib

    def _raise_missing(name: str, package: str | None = None) -> Any:
        if name == "honua_sdk.grpc":
            raise ModuleNotFoundError("No module named 'grpc'", name="grpc")
        return real_import(name, package)

    real_import = importlib.import_module
    monkeypatch.setattr(importlib, "import_module", _raise_missing)
    with pytest.raises(ImportError, match=r'pip install "honua-sdk\[grpc\]"'):
        import_grpc_module()


# --- PY-047: unified manifest discovery & OData entity_set routing ---


def test_connect_and_capabilities_match_and_respect_available_flag() -> None:
    manifest = {
        "serverVersion": "2026.5.0",
        "capabilities": [
            {"key": "ogc-features", "supported": True, "enabled": True, "available": True},
            {"key": "grpc", "supported": True, "enabled": True, "available": False},
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/capabilities":
            return httpx.Response(404)
        if request.url.path == "/api/v1/capabilities/manifest":
            return httpx.Response(200, json=manifest)
        return httpx.Response(404)

    with connect("https://demo.honua.io", transport=httpx.MockTransport(handler)) as client:
        caps = client.capabilities()
        assert client.discovered_capabilities == caps
        assert caps.supports("ogc-features") is True
        assert caps.supports("grpc") is False
        assert DataPlaneCapabilities.from_manifest(manifest) == caps


def test_manifest_merges_readiness_and_catalog_protocols() -> None:
    manifest = {
        "serverVersion": "2026.5.0",
        "capabilities": [
            {"key": "ogc-features", "supported": True, "enabled": True, "available": True},
            {"key": "grpc", "supported": True, "enabled": True, "available": False},
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/capabilities/manifest":
            return httpx.Response(200, json=manifest)
        if request.url.path == "/healthz/ready":
            return httpx.Response(200, json={"protocols": ["geoservices-feature-service"], "status": "Ready"})
        if request.url.path == "/rest/services":
            return httpx.Response(200, json={"services": [{"name": "parcels", "type": "FeatureServer"}]})
        return httpx.Response(404)

    with connect("https://demo.honua.io", transport=httpx.MockTransport(handler)) as client:
        caps = client.capabilities()
        assert "geoservices-feature-service" in caps.protocols
        assert caps.features.get("readiness") is True
        assert caps.supports("ogc-features") is True
        assert caps.supports("grpc") is False


def test_odata_source_reads_named_entity_set() -> None:
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(200, json={"value": [{"Id": 1, "Name": "Order A"}], "@odata.count": 1})

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(handler)) as client:
        source = client.source(
            SourceDescriptor(
                id="orders",
                protocol="odata",
                locator=SourceLocator(entity_set="Orders"),
            )
        )
        result = source.query(limit=10)
        assert len(result.features) == 1
        assert paths == ["/odata/Orders"]

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError, match="single path segment"):
            client.odata().entity_set("../admin")


# --- PY-048: reject non-Honua hosts at connect ---


def test_connect_rejects_plain_404_web_server_with_actionable_error() -> None:
    with pytest.raises(HonuaResponseError) as exc_info:
        connect("https://not-honua.example", transport=httpx.MockTransport(lambda _r: httpx.Response(404)))

    msg = str(exc_info.value)
    assert msg.startswith("HTTP 404: https://not-honua.example/ did not answer")
    assert "/api/v1/capabilities" in msg
    assert "404" in msg
    assert "Check" in msg


@pytest.mark.anyio
async def test_async_connect_rejects_plain_404_web_server() -> None:
    with pytest.raises(HonuaResponseError, match="https://not-honua.example"):
        await async_connect(
            "https://not-honua.example",
            transport=httpx.MockTransport(lambda _r: httpx.Response(404)),
        )


def test_connect_still_accepts_minimal_honua_readiness_server() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/healthz/ready":
            return httpx.Response(200, json={"status": "ready", "version": "2026.1.0"})
        return httpx.Response(404)

    with connect("https://minimal.honua.io", transport=httpx.MockTransport(handler)) as client:
        assert client.discovered_capabilities is not None
        assert client.discovered_capabilities.server_version == "2026.1.0"
