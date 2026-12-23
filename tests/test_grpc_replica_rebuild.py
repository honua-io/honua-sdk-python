"""A gRPC replica that the server cannot continue is downloaded again without losing local edits."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import grpc
import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.protocols.replica_sync import (
    AsyncReplicaSyncClient,
    LocalEditDraft,
    LocalReplicaState,
    LocalReplicaStore,
    ReplicaGrpcSyncOptions,
    ReplicaPageFeature,
    ReplicaPageRequest,
    ReplicaPageResponse,
    ReplicaSyncClient,
)

pytestmark = pytest.mark.anyio

OPTIONS = ReplicaGrpcSyncOptions(layer_id=0, page_size=2)
CHECKPOINT_EXPIRED = "Invalid or expired replica checkpoint. Reinitialize the replica."


class _RpcError(grpc.RpcError):
    def __init__(self, code: grpc.StatusCode, details: str) -> None:
        super().__init__(details)
        self._answer = (code, details)

    def code(self) -> grpc.StatusCode:
        return self._answer[0]

    def details(self) -> str:
        return self._answer[1]


class _LayerServer:
    """Serves snapshots and deltas of a layer, and forgets positions the way the server does."""

    def __init__(self, names: dict[int, str]) -> None:
        self.names = dict(names)
        self.changed: list[int] = []
        self.requests: list[tuple[str | None, str | None]] = []
        self.checkpoint = "checkpoint-1"
        self.expired: set[str | None] = set()
        self.unavailable_after: int | None = None

    def download(self, request: ReplicaPageRequest) -> ReplicaPageResponse:
        if self.unavailable_after is not None and len(self.requests) >= self.unavailable_after:
            raise _RpcError(grpc.StatusCode.UNAVAILABLE, "connection lost")
        self.requests.append((request.checkpoint, request.page_token))
        if request.checkpoint in self.expired:
            raise _RpcError(grpc.StatusCode.FAILED_PRECONDITION, CHECKPOINT_EXPIRED)
        if request.page_token in self.expired:
            raise _RpcError(grpc.StatusCode.INVALID_ARGUMENT, "Invalid or expired replica page token.")
        kind, start = "snapshot", 0
        if request.page_token is not None:
            kind, _, position = request.page_token.partition(":")
            start = int(position)
        elif request.checkpoint is not None:
            kind = "delta"
        ids = sorted(self.names) if kind == "snapshot" else self.changed
        window, rest = ids[start : start + request.page_size], ids[start + request.page_size :]
        return ReplicaPageResponse(
            upserts=tuple(ReplicaPageFeature(oid, {"name": self.names[oid]}) for oid in window if oid in self.names),
            deleted_object_ids=tuple(oid for oid in window if oid not in self.names),
            next_page_token=f"{kind}:{start + request.page_size}" if rest else None,
            checkpoint=None if rest else self.checkpoint,
        )

    def unary_unary(self, _: str, **__: Any) -> Callable[..., ReplicaPageResponse]:
        return self.download


class _ExpiredOnce(set[str]):
    """Positions that are gone once. A new download issues new ones."""

    def __contains__(self, position: object) -> bool:
        present = super().__contains__(position)
        self.discard(str(position))
        return present


class _AsyncChannel:
    def __init__(self, server: _LayerServer) -> None:
        self._server = server

    def unary_unary(self, _: str, **__: Any) -> Callable[..., Any]:
        async def call(request: ReplicaPageRequest) -> ReplicaPageResponse:
            return self._server.download(request)

        return call


def _names(store: LocalReplicaStore, state: LocalReplicaState) -> dict[int, str]:
    return {row.object_id: row.attributes["name"] for row in store.list_features(state.replica_id, 0)}


@contextmanager
def _synced(server: _LayerServer) -> Iterator[tuple[ReplicaSyncClient, LocalReplicaStore, LocalReplicaState]]:
    transport = httpx.MockTransport(lambda _: httpx.Response(500))
    with HonuaClient("https://example.test", transport=transport) as client, LocalReplicaStore() as store:
        sync = ReplicaSyncClient(client, "field_ops")
        state = sync.sync_grpc_replica(store, server, OPTIONS)
        store.set_object_id_fields(state.replica_id, {0: "OBJECTID"})
        store.queue_edit(state.replica_id, LocalEditDraft(0, "add", payload={"attributes": {"name": "unsent"}}))
        server.requests.clear()
        yield sync, store, state


def _layer_that_expired() -> _LayerServer:
    return _LayerServer({1: "one", 2: "two", 3: "three"})


def _expire_and_change(server: _LayerServer) -> None:
    server.expired = {"checkpoint-1"}
    server.checkpoint = "checkpoint-2"
    server.names = {2: "two", 3: "renamed", 4: "four"}


def test_an_expired_checkpoint_rebuilds_the_replica_and_keeps_unsent_edits() -> None:
    server = _layer_that_expired()
    with _synced(server) as (sync, store, state):
        _expire_and_change(server)

        rebuilt = sync.sync_grpc_replica(store, server, OPTIONS)

        assert (rebuilt.checkpoint, rebuilt.page_token) == ("checkpoint-2", None)
        assert _names(store, state) == {2: "two", 3: "renamed", 4: "four"}
        assert [edit.payload for edit in store.list_pending_edits(state.replica_id)] == [
            {"attributes": {"name": "unsent"}}
        ]
        server.requests.clear()
        sync.sync_grpc_replica(store, server, OPTIONS)
        assert server.requests == [("checkpoint-2", None)]


async def test_the_async_client_rebuilds_the_replica() -> None:
    server = _layer_that_expired()
    transport = httpx.MockTransport(lambda _: httpx.Response(500))
    async with AsyncHonuaClient("https://example.test", transport=transport) as client:
        with LocalReplicaStore() as store:
            sync = AsyncReplicaSyncClient(client, "field_ops")
            await sync.sync_grpc_replica(store, _AsyncChannel(server), OPTIONS)
            _expire_and_change(server)
            state = await sync.sync_grpc_replica(store, _AsyncChannel(server), OPTIONS)
            assert state.checkpoint == "checkpoint-2"
            assert _names(store, state) == {2: "two", 3: "renamed", 4: "four"}


def test_a_rebuild_that_fails_part_way_keeps_the_features_and_starts_again() -> None:
    server = _layer_that_expired()
    with _synced(server) as (sync, store, state):
        _expire_and_change(server)
        server.unavailable_after = 2
        with pytest.raises(grpc.RpcError, match="connection lost"):
            sync.sync_grpc_replica(store, server, OPTIONS)
        assert _names(store, state) == {1: "one", 2: "two", 3: "three"}

        server.unavailable_after = None
        sync.sync_grpc_replica(store, server, OPTIONS)
        assert _names(store, state) == {2: "two", 3: "renamed", 4: "four"}


def test_an_expired_page_token_continues_from_the_checkpoint() -> None:
    server = _layer_that_expired()
    with _synced(server) as (sync, store, state):
        server.names = {2: "two", 3: "renamed", 4: "four"}
        server.changed = [1, 3, 4]
        server.unavailable_after = 1
        with pytest.raises(grpc.RpcError, match="connection lost"):
            sync.sync_grpc_replica(store, server, OPTIONS)
        server.unavailable_after = None
        server.expired = _ExpiredOnce({"delta:2"})
        server.requests.clear()

        sync.sync_grpc_replica(store, server, OPTIONS)

        assert server.requests == [(None, "delta:2"), ("checkpoint-1", None), (None, "delta:2")]
        assert _names(store, state) == {2: "two", 3: "renamed", 4: "four"}


def test_an_expired_page_token_of_the_first_download_starts_it_again() -> None:
    server = _layer_that_expired()
    server.unavailable_after = 1
    transport = httpx.MockTransport(lambda _: httpx.Response(500))
    with HonuaClient("https://example.test", transport=transport) as client, LocalReplicaStore() as store:
        sync = ReplicaSyncClient(client, "field_ops")
        with pytest.raises(grpc.RpcError, match="connection lost"):
            sync.sync_grpc_replica(store, server, OPTIONS)
        server.unavailable_after = None
        server.expired = _ExpiredOnce({"snapshot:2"})
        del server.names[1]
        state = sync.sync_grpc_replica(store, server, OPTIONS)
        assert _names(store, state) == {2: "two", 3: "three"}
        assert state.checkpoint == "checkpoint-1"


def test_another_failed_precondition_is_raised() -> None:
    server = _layer_that_expired()
    with _synced(server) as (sync, store, state):

        def refuse(_: ReplicaPageRequest) -> ReplicaPageResponse:
            server.requests.append((None, None))
            raise _RpcError(grpc.StatusCode.FAILED_PRECONDITION, "Replica downloads require a managed layer.")

        server.download = refuse  # type: ignore[method-assign]
        with pytest.raises(grpc.RpcError, match="managed layer"):
            sync.sync_grpc_replica(store, server, OPTIONS)
        assert len(server.requests) == 1
        assert _names(store, state) == {1: "one", 2: "two", 3: "three"}


def test_a_rebuild_without_a_new_checkpoint_forgets_the_expired_one() -> None:
    with _synced(_layer_that_expired()) as (_, store, state):
        page = ReplicaPageResponse(
            upserts=(ReplicaPageFeature(2, {"name": "two"}),),
            deleted_object_ids=(),
            next_page_token=None,
            checkpoint=None,
        )
        rebuilt = store.replace_with_replica_pages(state.replica_id, 0, [page])
        assert (rebuilt.checkpoint, rebuilt.page_token) == (None, None)


def test_a_refused_first_download_is_not_repeated() -> None:
    server = _layer_that_expired()
    server.expired = {None}
    transport = httpx.MockTransport(lambda _: httpx.Response(500))
    with HonuaClient("https://example.test", transport=transport) as client, LocalReplicaStore() as store:
        with pytest.raises(grpc.RpcError, match="Reinitialize"):
            ReplicaSyncClient(client, "field_ops").sync_grpc_replica(store, server, OPTIONS)
    assert server.requests == [(None, None)]
