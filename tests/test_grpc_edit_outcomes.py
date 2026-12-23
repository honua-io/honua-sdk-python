"""An edit over gRPC whose reply is lost is repeated under its key, or reported as an unknown outcome."""

from __future__ import annotations

import inspect
from collections.abc import Iterator
from concurrent import futures
from typing import Any

import pytest

from honua_sdk import (
    AsyncHonuaClient,
    HonuaClient,
    HonuaGrpcError,
    HonuaTimeoutError,
    HonuaTransportError,
)

grpc = pytest.importorskip("grpc")

from honua_sdk.grpc._generated.geospatial.v1 import feature_service_pb2 as messages
from honua_sdk.grpc._generated.geospatial.v1 import feature_service_pb2_grpc as services

pytestmark = pytest.mark.anyio
ADDED = [{"attributes": {"name": "Pier"}, "geometry": {"x": 1.0, "y": 2.0}}]


class _Layer(services.FeatureServiceServicer):
    """Stores every edit once per key, and answers the first ``lost_replies`` of them with ``status``."""

    def __init__(self) -> None:
        self.lost_replies = 0
        self.status = grpc.StatusCode.UNAVAILABLE
        self.keys: list[str] = []
        self.rows: dict[str, str] = {}
        self.target = ""

    def ApplyEdits(self, request: Any, context: Any) -> messages.ApplyEditsResponse:
        self.keys.append(request.idempotency_key)
        self.rows[request.idempotency_key or f"attempt {len(self.keys)}"] = "Pier"
        if len(self.keys) <= self.lost_replies:
            context.abort(self.status, "the reply is lost")
        response = messages.ApplyEditsResponse()
        response.add_results.add(success=True, object_id=7)
        return response


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("honua_sdk._retry_core.random.uniform", lambda low, high: 0.0)


@pytest.fixture
def layer() -> Iterator[_Layer]:
    layer = _Layer()
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=2))
    services.add_FeatureServiceServicer_to_server(layer, server)
    port = server.add_insecure_port("127.0.0.1:0")
    server.start()
    layer.target = f"127.0.0.1:{port}"
    yield layer
    server.stop(None).wait()


async def _add(client_type: Any, layer: _Layer, **options: Any) -> Any:
    client = client_type(f"http://{layer.target}", max_retries=options.pop("max_retries", 3))
    try:
        result = client.layer("harbour", 0, protocol="grpc").apply_edits(adds=ADDED, **options)
        return await result if inspect.isawaitable(result) else result
    finally:
        closed = client.close()
        if inspect.isawaitable(closed):
            await closed


both_clients = pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])


@both_clients
@pytest.mark.parametrize("status", [grpc.StatusCode.UNAVAILABLE, grpc.StatusCode.DEADLINE_EXCEEDED])
async def test_an_edit_with_a_key_is_repeated_under_that_key(
    client_type: Any, status: Any, layer: _Layer
) -> None:
    layer.lost_replies, layer.status = 2, status

    result = await _add(client_type, layer, idempotency_key="pier-1")

    assert result.all_succeeded
    assert layer.keys == ["pier-1"] * 3
    assert len(layer.rows) == 1


@both_clients
@pytest.mark.parametrize("key", [None, "", "  "])
async def test_an_edit_without_a_key_is_sent_once_and_its_outcome_is_unknown(
    client_type: Any, key: str | None, layer: _Layer
) -> None:
    layer.lost_replies = 1

    with pytest.raises(HonuaTransportError, match="the reply is lost") as caught:
        await _add(client_type, layer, idempotency_key=key)

    assert isinstance(caught.value, HonuaGrpcError)
    assert caught.value.code is grpc.StatusCode.UNAVAILABLE
    assert layer.keys == [""]


@both_clients
async def test_an_edit_that_ran_out_of_time_raises_the_timeout_error(
    client_type: Any, layer: _Layer
) -> None:
    layer.lost_replies, layer.status = 1, grpc.StatusCode.DEADLINE_EXCEEDED

    with pytest.raises(HonuaTimeoutError) as caught:
        await _add(client_type, layer)

    assert isinstance(caught.value, HonuaGrpcError)


@both_clients
async def test_an_edit_that_the_server_refuses_is_not_repeated(client_type: Any, layer: _Layer) -> None:
    layer.lost_replies, layer.status = 1, grpc.StatusCode.INVALID_ARGUMENT

    with pytest.raises(HonuaGrpcError) as caught:
        await _add(client_type, layer, idempotency_key="pier-1")

    assert not isinstance(caught.value, HonuaTransportError)
    assert layer.keys == ["pier-1"]


@both_clients
@pytest.mark.parametrize("max_retries", [0, 1])
async def test_the_retry_budget_of_the_client_bounds_the_attempts(
    client_type: Any, max_retries: int, layer: _Layer
) -> None:
    layer.lost_replies = 5

    with pytest.raises(HonuaTransportError):
        await _add(client_type, layer, max_retries=max_retries, idempotency_key="pier-1")

    assert len(layer.keys) == 1 + max_retries
