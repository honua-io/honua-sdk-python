"""A queue larger than the server's edit limit is sent in requests the server accepts."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from _replica_server import REPLICA, ReplicaServer
from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.errors import HonuaHttpError
from honua_sdk.protocols.replica_sync import (
    AsyncReplicaSyncClient,
    CreateReplicaOptions,
    LocalEditDraft,
    LocalReplicaStore,
    ReplicaSyncClient,
)

pytestmark = pytest.mark.anyio


class _LimitedServer(ReplicaServer):
    """Refuses a whole upload that is over the limit, as the FeatureServer does."""

    def __init__(self, rows: dict[int, str] | None = None, *, per_operation: int = 500, per_request: int = 2500) -> None:
        super().__init__(rows)
        self.per_operation = per_operation
        self.per_request = per_request
        self.too_large_above: int | None = None
        self.refusals = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        refusal = self._refusal(request)
        self.refusals += refusal is not None
        return refusal or super().__call__(request)

    def _refusal(self, request: httpx.Request) -> httpx.Response | None:
        if not request.url.path.endswith("synchronizeReplica"):
            return None
        counts = self._operation_counts(request)
        if self.too_large_above is not None and counts.total() > self.too_large_above:
            return httpx.Response(413, json={"error": {"code": 413, "message": "Request body too large."}})
        if counts.total() > self.per_request:
            return _bad_request(f"Uploaded replica edits exceed the maximum of {self.per_request} edits per transaction.")
        if max(counts.values()) > self.per_operation:
            return _bad_request(f"Uploaded replica edits exceed the maximum of {self.per_operation} features per operation.")
        return None

    @staticmethod
    def _operation_counts(request: httpx.Request) -> Counter[str]:
        (entry,) = json.loads(parse_qs(request.content.decode())["edits"][0])
        return Counter({operation: len(items) for operation, items in entry["features"].items()})


def _bad_request(message: str) -> httpx.Response:
    return httpx.Response(400, json={"error": {"code": 400, "message": message}})


@contextmanager
def _offline(server: ReplicaServer) -> Iterator[tuple[ReplicaSyncClient, LocalReplicaStore]]:
    with HonuaClient("http://example.test", transport=httpx.MockTransport(server)) as client:
        with LocalReplicaStore() as store:
            sync = ReplicaSyncClient(client, "field_ops")
            sync.create_replica(CreateReplicaOptions("tablet", layers=[0]), store=store)
            yield sync, store


def _queue_adds(store: LocalReplicaStore, count: int) -> list[str]:
    names = [f"hydrant {number}" for number in range(count)]
    for local_id, name in enumerate(names, start=1):
        store.queue_edit(REPLICA, LocalEditDraft(0, "add", -local_id, {"attributes": {"name": name}}))
    return names


def test_a_queue_over_the_default_limit_needs_no_refused_request() -> None:
    server = _LimitedServer()
    with _offline(server) as (sync, store):
        names = _queue_adds(store, 600)
        planned = store.build_pending_layer_edits(REPLICA)
        result = sync.push_edits(REPLICA, store=store)
        assert store.list_pending_edits(REPLICA) == ()
    assert [len(entry.adds) for entry in planned] == [500, 100]
    assert (result.success, result.applied_adds) == (True, 600)
    assert list(server.rows.values()) == names
    assert server.refusals == 0


@pytest.mark.parametrize("limits", [{"per_operation": 3}, {"per_request": 4}, {"per_operation": 1}])
def test_a_lower_limit_is_taken_from_the_refusal(limits: dict[str, int]) -> None:
    server = _LimitedServer(**limits)
    with _offline(server) as (sync, store):
        names = _queue_adds(store, 10)
        assert sync.push_edits(REPLICA, store=store).applied_adds == 10
    assert list(server.rows.values()) == names
    assert server.refusals == 1


def test_a_request_body_that_is_too_large_is_halved_until_it_fits() -> None:
    server = _LimitedServer()
    server.too_large_above = 3
    with _offline(server) as (sync, store):
        names = _queue_adds(store, 10)
        assert sync.push_edits(REPLICA, store=store).success
    assert list(server.rows.values()) == names
    assert [len(entry["features"]["adds"]) for entry in server.uploads] == [2, 2, 2, 2, 2]


def test_edits_of_one_feature_keep_their_order_across_requests() -> None:
    server = _LimitedServer({5: "old", 6: "old"}, per_request=2)
    edits: list[tuple[Any, ...]] = [
        ("update", 5, "first"),
        ("add", -1, "draft"),
        ("update", -1, "final"),
        ("update", 5, "second"),
        ("add", -2, "short-lived"),
        ("update", 6, "last words"),
        ("delete", 6, None),
        ("delete", -2, None),
        ("update", 5, "third"),
    ]
    with _offline(server) as (sync, store):
        for operation, object_id, name in edits:
            payload = {"attributes": {"name": name}} if name is not None else None
            store.queue_edit(REPLICA, LocalEditDraft(0, operation, object_id, payload))
        assert sync.push_edits(REPLICA, store=store).success
        assert store.list_pending_edits(REPLICA) == ()
    assert server.rows == {5: "third", 101: "final"}


@pytest.mark.parametrize("too_large_above", [None, 0])
def test_a_refusal_that_no_split_can_cure_is_raised(too_large_above: int | None) -> None:
    server = _LimitedServer(per_operation=0)
    server.too_large_above = too_large_above
    with _offline(server) as (sync, store):
        _queue_adds(store, 3)
        with pytest.raises(HonuaHttpError):
            sync.push_edits(REPLICA, store=store)
        assert [edit.rejection for edit in store.list_pending_edits(REPLICA)] == [None, None, None]
        assert store.clear_pending_edits(REPLICA, [edit.edit_id for edit in store.list_pending_edits(REPLICA)]) == 3


async def test_the_async_client_splits_the_same_way() -> None:
    server = _LimitedServer(per_operation=3)
    async with AsyncHonuaClient("http://example.test", transport=httpx.MockTransport(server)) as client:
        with LocalReplicaStore() as store:
            sync = AsyncReplicaSyncClient(client, "field_ops")
            await sync.create_replica(CreateReplicaOptions("tablet", layers=[0]), store=store)
            names = _queue_adds(store, 7)
            assert (await sync.push_edits(REPLICA, store=store)).applied_adds == 7
    assert list(server.rows.values()) == names
