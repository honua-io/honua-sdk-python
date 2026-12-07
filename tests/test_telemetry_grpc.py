"""Unit tests for OpenTelemetry instrumentation across sync and async gRPC clients."""

from __future__ import annotations

import asyncio
import importlib
from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

import grpc
import pytest

from honua_sdk.errors import HonuaGrpcError
from honua_sdk.grpc._client import HonuaGrpcAsyncClient, HonuaGrpcClient
from honua_sdk.grpc._edits import ApplyEditsRequest
from honua_sdk.grpc._generated.geospatial.v1 import feature_service_pb2 as pb2
from honua_sdk.grpc._models import QueryFeaturesRequest
from honua_sdk.telemetry import (
    ATTR_ERROR_TYPE,
    ATTR_FAILURE_CODE,
    ATTR_FAILURE_CORRELATION_ID,
    ATTR_FAILURE_KIND,
    ATTR_FAILURE_RETRY_AFTER_SECONDS,
    ATTR_FAILURE_RETRYABLE,
    ATTR_PROTOCOL,
    ATTR_RETRY_COUNT,
    ATTR_RETRY_REASON,
    ATTR_RPC_GRPC_STATUS_CODE,
    ATTR_RPC_METHOD,
    ATTR_RPC_SERVICE,
    ATTR_RPC_SYSTEM,
    ATTR_STATUS_CODE,
    REQUEST_COUNT_METRIC_NAME,
    REQUEST_DURATION_METRIC_NAME,
    REQUEST_ERRORS_METRIC_NAME,
    REQUEST_RETRIES_METRIC_NAME,
    TelemetryConfig,
    configure_telemetry,
    disable_telemetry,
    reset_telemetry,
)
from tests._telemetry_fakes import _FakeMeter, _FakePropagator, _FakeSpanContext, _FakeTracer


class _SyncPageStream:
    def __init__(self, pages: list[pb2.FeaturePage], *, error: Exception | None = None) -> None:
        self._pages = iter(pages)
        self._error = error
        self.cancelled = False

    def __iter__(self) -> _SyncPageStream:
        return self

    def __next__(self) -> pb2.FeaturePage:
        if self._error is not None:
            raise self._error
        return next(self._pages)

    def cancel(self) -> bool:
        self.cancelled = True
        return True


class _AsyncPageStream:
    def __init__(self, pages: list[pb2.FeaturePage], *, park: bool = False) -> None:
        self._pages = iter(pages)
        self._park = park
        self.waiting = asyncio.Event()
        self.cancelled = False

    def __aiter__(self) -> _AsyncPageStream:
        return self

    async def __anext__(self) -> pb2.FeaturePage:
        if self._park:
            self.waiting.set()
            await asyncio.Future()
        try:
            return next(self._pages)
        except StopIteration as exc:
            raise StopAsyncIteration from exc

    def cancel(self) -> bool:
        self.cancelled = True
        return True


def _make_sync_client(*, metadata: list[tuple[str, str]] | None = None) -> tuple[HonuaGrpcClient, MagicMock]:
    with patch("honua_sdk.grpc._generated.geospatial.v1.feature_service_pb2_grpc.FeatureServiceStub") as stub_cls:
        stub = MagicMock()
        stub_cls.return_value = stub
        client = HonuaGrpcClient("localhost:50051", channel=MagicMock(), metadata=metadata)
    return client, stub


def _make_async_client(*, metadata: list[tuple[str, str]] | None = None) -> tuple[HonuaGrpcAsyncClient, MagicMock]:
    with patch("honua_sdk.grpc._generated.geospatial.v1.feature_service_pb2_grpc.FeatureServiceStub") as stub_cls:
        stub = MagicMock()
        stub.QueryFeatures = AsyncMock()
        stub.ApplyEdits = AsyncMock()
        stub_cls.return_value = stub
        client = HonuaGrpcAsyncClient("localhost:50051", channel=MagicMock(), metadata=metadata)
    return client, stub


@pytest.fixture(autouse=True)
def _restore_telemetry() -> Iterator[None]:
    reset_telemetry()
    try:
        yield
    finally:
        reset_telemetry()


def test_sync_grpc_query_and_edits_emit_spans_metrics_and_w3c_metadata() -> None:
    tracer = _FakeTracer(context=_FakeSpanContext(trace_state={"honua": "edge"}))
    meter = _FakeMeter()
    propagator = _FakePropagator(tracestate="vendor=propagated")
    configure_telemetry(TelemetryConfig(tracer=tracer, meter=meter, propagator=propagator))

    base_meta = [("authorization", "Bearer secret")]
    client, stub = _make_sync_client(metadata=base_meta)
    stub.QueryFeatures.return_value = pb2.QueryFeaturesResponse()
    stub.ApplyEdits.return_value = pb2.ApplyEditsResponse()

    client.query_features(QueryFeaturesRequest(service_id="svc", layer_id=0))
    assert client._metadata == base_meta
    sent_meta = dict(stub.QueryFeatures.call_args.kwargs["metadata"])
    assert sent_meta["authorization"] == "Bearer secret"
    assert sent_meta["traceparent"] == propagator.traceparent
    assert sent_meta["tracestate"] == "vendor=propagated"

    caller_tp = "00-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-bbbbbbbbbbbbbbbb-01"
    client_preset, stub_preset = _make_sync_client(metadata=[("traceparent", caller_tp)])
    stub_preset.ApplyEdits.return_value = pb2.ApplyEditsResponse()
    client_preset.apply_edits(ApplyEditsRequest(service_id="svc", layer_id=0))
    preset_meta = dict(stub_preset.ApplyEdits.call_args.kwargs["metadata"])
    assert preset_meta == {"traceparent": caller_tp}

    query_span, edits_span = tracer.spans
    assert query_span.name == "honua.grpc /geospatial.v1.FeatureService/QueryFeatures"
    assert query_span.attributes[ATTR_PROTOCOL] == "grpc"
    assert query_span.attributes[ATTR_RPC_SYSTEM] == "grpc"
    assert query_span.attributes[ATTR_RPC_SERVICE] == "geospatial.v1.FeatureService"
    assert query_span.attributes[ATTR_RPC_METHOD] == "QueryFeatures"
    assert query_span.attributes[ATTR_RPC_GRPC_STATUS_CODE] == 0
    assert query_span.attributes[ATTR_STATUS_CODE] == "OK"
    assert query_span.attributes[ATTR_RETRY_COUNT] == 0
    assert edits_span.name == "honua.grpc /geospatial.v1.FeatureService/ApplyEdits"
    assert meter.counters[REQUEST_COUNT_METRIC_NAME].adds == [
        (1, {ATTR_PROTOCOL: "grpc", ATTR_STATUS_CODE: "OK"}),
        (1, {ATTR_PROTOCOL: "grpc", ATTR_STATUS_CODE: "OK"}),
    ]
    assert len(meter.histograms[REQUEST_DURATION_METRIC_NAME].records) == 2
    assert meter.counters[REQUEST_ERRORS_METRIC_NAME].adds == []


def test_sync_grpc_error_records_failure_receipt_retries_and_cancelled_semantics() -> None:
    tracer, meter = _FakeTracer(), _FakeMeter()
    configure_telemetry(TelemetryConfig(tracer=tracer, meter=meter))
    client, stub = _make_sync_client()

    rpc_error = grpc.RpcError()
    rpc_error.code = lambda: grpc.StatusCode.UNAVAILABLE
    rpc_error.details = lambda: "backend overloaded"
    rpc_error.initial_metadata = lambda: (("x-correlation-id", "init-corr"),)
    rpc_error.trailing_metadata = lambda: (
        ("honua-error-kind", "unavailable"),
        ("honua-error-code", "backend_overloaded"),
        ("honua-retryable", "true"),
        ("x-correlation-id", "grpc-corr-7"),
        ("retry-after", "2.5"),
        ("grpc-previous-rpc-attempts", "2"),
    )
    stub.QueryFeatures.side_effect = rpc_error

    with pytest.raises(HonuaGrpcError):
        client.query_features(QueryFeaturesRequest(service_id="svc", layer_id=0))

    err_span = tracer.spans[0]
    assert err_span.attributes[ATTR_RPC_GRPC_STATUS_CODE] == 14
    assert err_span.attributes[ATTR_STATUS_CODE] == "UNAVAILABLE"
    assert err_span.attributes[ATTR_ERROR_TYPE] == "UNAVAILABLE"
    assert err_span.attributes[ATTR_FAILURE_KIND] == "unavailable"
    assert err_span.attributes[ATTR_FAILURE_CODE] == "backend_overloaded"
    assert err_span.attributes[ATTR_FAILURE_RETRYABLE] is True
    assert err_span.attributes[ATTR_FAILURE_CORRELATION_ID] == "grpc-corr-7"
    assert err_span.attributes[ATTR_FAILURE_RETRY_AFTER_SECONDS] == pytest.approx(2.5)
    assert err_span.attributes[ATTR_RETRY_COUNT] == 2
    assert meter.counters[REQUEST_ERRORS_METRIC_NAME].adds == [
        (1, {ATTR_PROTOCOL: "grpc", ATTR_STATUS_CODE: "UNAVAILABLE", ATTR_ERROR_TYPE: "UNAVAILABLE"})
    ]
    assert meter.counters[REQUEST_RETRIES_METRIC_NAME].adds == [
        (1, {ATTR_PROTOCOL: "grpc", ATTR_STATUS_CODE: "UNAVAILABLE", ATTR_RETRY_REASON: "UNAVAILABLE"}),
        (1, {ATTR_PROTOCOL: "grpc", ATTR_STATUS_CODE: "UNAVAILABLE", ATTR_RETRY_REASON: "UNAVAILABLE"}),
    ]

    cancel_err = grpc.RpcError()
    cancel_err.code = lambda: grpc.StatusCode.CANCELLED
    cancel_err.details = lambda: "caller cancelled"
    stub.QueryFeatures.side_effect = cancel_err
    with pytest.raises(HonuaGrpcError):
        client.query_features(QueryFeaturesRequest(service_id="svc", layer_id=0))

    cancel_span = tracer.spans[1]
    assert cancel_span.attributes[ATTR_RPC_GRPC_STATUS_CODE] == 1
    assert cancel_span.attributes[ATTR_STATUS_CODE] == "CANCELLED"
    assert ATTR_ERROR_TYPE not in cancel_span.attributes
    assert len(meter.counters[REQUEST_ERRORS_METRIC_NAME].adds) == 1


def test_sync_grpc_stream_success_early_close_and_decode_error() -> None:
    tracer, meter = _FakeTracer(), _FakeMeter()
    configure_telemetry(TelemetryConfig(tracer=tracer, meter=meter))
    client, stub = _make_sync_client()

    stub.QueryFeaturesStream.return_value = _SyncPageStream([pb2.FeaturePage(is_last_page=True)])
    assert len(list(client.query_features_stream(QueryFeaturesRequest(service_id="svc", layer_id=0)))) == 1

    stub.QueryFeaturesStream.return_value = _SyncPageStream([pb2.FeaturePage(), pb2.FeaturePage(is_last_page=True)])
    pages = client.query_features_stream(QueryFeaturesRequest(service_id="svc", layer_id=0))
    next(pages)
    pages.close()

    stub.QueryFeaturesStream.return_value = _SyncPageStream([pb2.FeaturePage(is_last_page=True)])
    with (
        patch("honua_sdk.grpc._client.adapter.from_proto_page", side_effect=ValueError("bad geometry")),
        pytest.raises(ValueError, match="bad geometry"),
    ):
        list(client.query_features_stream(QueryFeaturesRequest(service_id="svc", layer_id=0)))

    assert tracer.spans[0].attributes[ATTR_RPC_GRPC_STATUS_CODE] == 0
    assert tracer.spans[1].attributes[ATTR_RPC_GRPC_STATUS_CODE] == 0
    assert tracer.spans[2].attributes[ATTR_RPC_GRPC_STATUS_CODE] == 2
    assert tracer.spans[2].attributes[ATTR_ERROR_TYPE] == "ValueError"
    assert meter.counters[REQUEST_ERRORS_METRIC_NAME].adds == [
        (1, {ATTR_PROTOCOL: "grpc", ATTR_STATUS_CODE: "UNKNOWN", ATTR_ERROR_TYPE: "ValueError"})
    ]


@pytest.mark.anyio
async def test_async_grpc_unary_edits_stream_and_cancellation() -> None:
    tracer = _FakeTracer(context=_FakeSpanContext(trace_state={"honua": "async-node"}))
    meter = _FakeMeter()
    configure_telemetry(TelemetryConfig(tracer=tracer, meter=meter))
    client, stub = _make_async_client(metadata=[("x-api-key", "k1")])

    stub.QueryFeatures.return_value = pb2.QueryFeaturesResponse()
    await client.query_features(QueryFeaturesRequest(service_id="svc", layer_id=0))
    sent_meta = dict(stub.QueryFeatures.call_args.kwargs["metadata"])
    assert sent_meta["traceparent"] == "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
    assert sent_meta["tracestate"] == "honua=async-node"

    stub.ApplyEdits.side_effect = grpc.aio.AioRpcError(
        grpc.StatusCode.PERMISSION_DENIED,
        grpc.aio.Metadata(),
        grpc.aio.Metadata(
            ("honua-error-kind", "authorization"),
            ("honua-error-code", "layer_read_only"),
            ("honua-retryable", "false"),
            ("x-correlation-id", "async-corr-9"),
        ),
        "permission denied",
    )
    with pytest.raises(HonuaGrpcError):
        await client.apply_edits(ApplyEditsRequest(service_id="svc", layer_id=0))

    stub.QueryFeaturesStream.return_value = _AsyncPageStream([pb2.FeaturePage(is_last_page=True)])
    stream_pages = [page async for page in client.query_features_stream(QueryFeaturesRequest(service_id="svc", layer_id=0))]
    assert len(stream_pages) == 1

    parked = _AsyncPageStream([], park=True)
    stub.QueryFeaturesStream.return_value = parked
    ait = client.query_features_stream(QueryFeaturesRequest(service_id="svc", layer_id=0))
    task = asyncio.create_task(anext(ait))
    await asyncio.wait_for(parked.waiting.wait(), timeout=2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await ait.aclose()

    assert tracer.spans[0].attributes[ATTR_STATUS_CODE] == "OK"
    assert tracer.spans[1].attributes[ATTR_RPC_GRPC_STATUS_CODE] == 7
    assert tracer.spans[1].attributes[ATTR_FAILURE_KIND] == "authorization"
    assert tracer.spans[1].attributes[ATTR_FAILURE_CODE] == "layer_read_only"
    assert tracer.spans[1].attributes[ATTR_FAILURE_RETRYABLE] is False
    assert tracer.spans[1].attributes[ATTR_FAILURE_CORRELATION_ID] == "async-corr-9"
    assert tracer.spans[2].attributes[ATTR_STATUS_CODE] == "OK"
    assert tracer.spans[3].attributes[ATTR_RPC_GRPC_STATUS_CODE] == 1
    assert tracer.spans[3].attributes[ATTR_STATUS_CODE] == "CANCELLED"
    assert meter.counters[REQUEST_ERRORS_METRIC_NAME].adds == [
        (1, {ATTR_PROTOCOL: "grpc", ATTR_STATUS_CODE: "PERMISSION_DENIED", ATTR_ERROR_TYPE: "PERMISSION_DENIED"})
    ]


@pytest.mark.anyio
async def test_grpc_noop_when_otel_absent_or_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = importlib.import_module
    monkeypatch.setattr(
        importlib,
        "import_module",
        lambda name, pkg=None: (_ for _ in ()).throw(ImportError(name)) if name.startswith("opentelemetry") else real_import(name, pkg),
    )
    reset_telemetry()

    base_meta = [("authorization", "Bearer raw")]
    sync_client, sync_stub = _make_sync_client(metadata=base_meta)
    sync_stub.QueryFeatures.return_value = pb2.QueryFeaturesResponse()
    sync_client.query_features(QueryFeaturesRequest(service_id="svc", layer_id=0))
    assert sync_stub.QueryFeatures.call_args.kwargs["metadata"] == base_meta

    disable_telemetry()
    async_client, async_stub = _make_async_client(metadata=base_meta)
    async_stub.QueryFeatures.return_value = pb2.QueryFeaturesResponse()
    await async_client.query_features(QueryFeaturesRequest(service_id="svc", layer_id=0))
    assert async_stub.QueryFeatures.call_args.kwargs["metadata"] == base_meta
