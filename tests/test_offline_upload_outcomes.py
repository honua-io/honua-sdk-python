"""Queued offline edits are uploaded once, whatever happens to the reply."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from _lost_reply_server import LostReplyServer
from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk._retry import RetryTransport
from honua_sdk.errors import HonuaHttpError, HonuaTransportError
from honua_sdk.protocols.replica_sync import (
    AsyncReplicaSyncClient,
    HonuaReplicaSyncError,
    LocalEditDraft,
    LocalReplicaState,
    LocalReplicaStore,
    ReplicaLayerEdits,
    ReplicaSyncClient,
    SynchronizeReplicaOptions,
)

pytestmark = pytest.mark.anyio

REPLICA = "rep-1"


def _form(request: httpx.Request) -> dict[str, str]:
    return {name: values[0] for name, values in parse_qs(request.content.decode()).items()}


class _Layers:
    """Applies uploads the way the server does: adds, then updates, then deletes of a request."""

    def __init__(self) -> None:
        self.rows: dict[int, dict[int, dict[str, Any]]] = {}
        self.uploads: list[dict[str, Any]] = []
        self._next_id = 100

    def upload(self, request: httpx.Request) -> Mapping[str, Any]:
        (entry,) = json.loads(_form(request)["edits"])
        self.uploads.append(entry)
        rows = self.rows.setdefault(entry["id"], {})
        features = entry["features"]
        for add in features.get("adds", []):
            self._next_id += 1
            rows[self._next_id] = dict(add["attributes"])
        for update in features.get("updates", []):
            rows[update["attributes"]["OBJECTID"]].update(update["attributes"])
        for object_id in features.get("deleteIds", []):
            rows.pop(object_id, None)
        return {
            "success": True,
            "replicaID": REPLICA,
            "syncDirection": "upload",
            "serverGen": 11,
            "appliedAdds": len(features.get("adds", [])),
            "appliedUpdates": len(features.get("updates", [])),
            "appliedDeletes": len(features.get("deleteIds", [])),
        }

    def names(self, layer_id: int = 0) -> list[str]:
        return [row["name"] for row in self.rows.get(layer_id, {}).values()]


def _open_store(path: Path | str = ":memory:") -> LocalReplicaStore:
    store = LocalReplicaStore(path)
    if store.get_replica(REPLICA) is None:
        store.save_replica(LocalReplicaState(replica_id=REPLICA, service_id="field_ops", replica_name="t", server_gen=10))
        store.set_object_id_fields(REPLICA, {0: "OBJECTID", 1: "OBJECTID"})
    return store


def _add(name: str, layer_id: int = 0) -> LocalEditDraft:
    return LocalEditDraft(layer_id, "add", payload={"attributes": {"name": name}})


def _client(handler: Callable[[httpx.Request], httpx.Response]) -> HonuaClient:
    return HonuaClient("http://example.test", transport=httpx.MockTransport(handler))


async def test_push_creates_one_row_when_the_first_reply_is_lost() -> None:
    layers, async_layers = _Layers(), _Layers()
    server, async_server = LostReplyServer(layers.upload), LostReplyServer(async_layers.upload)
    with _client(server) as client, _open_store() as store:
        sync = ReplicaSyncClient(client, "field_ops")
        store.queue_edit(REPLICA, _add("hydrant"))
        with pytest.raises(HonuaTransportError):
            sync.push_edits(REPLICA, store=store)
        assert len(store.list_pending_edits(REPLICA)) == 1
        assert sync.push_edits(REPLICA, store=store).applied_adds == 1
        assert store.list_pending_edits(REPLICA) == ()
    async with AsyncHonuaClient("http://example.test", transport=httpx.MockTransport(async_server)) as async_client:
        with _open_store() as store:
            async_sync = AsyncReplicaSyncClient(async_client, "field_ops")
            store.queue_edit(REPLICA, _add("hydrant"))
            with pytest.raises(HonuaTransportError):
                await async_sync.push_edits(REPLICA, store=store)
            assert (await async_sync.push_edits(REPLICA, store=store)).applied_adds == 1
    assert layers.names() == async_layers.names() == ["hydrant"]


def test_push_creates_one_row_when_the_transport_retries() -> None:
    layers = _Layers()
    server = LostReplyServer(layers.upload)
    transport = RetryTransport(
        httpx.MockTransport(server), retry_methods=frozenset({"POST"}), backoff_initial=0, jitter=False
    )
    with HonuaClient("http://example.test", transport=transport) as client, _open_store() as store:
        store.queue_edit(REPLICA, _add("hydrant"))
        assert ReplicaSyncClient(client, "field_ops").push_edits(REPLICA, store=store).success
    assert layers.names() == ["hydrant"]
    assert len(server.keys) == 2


def test_the_same_request_is_sent_again_after_a_restart(tmp_path: Path) -> None:
    path = tmp_path / "field.sqlite"
    layers = _Layers()
    server = LostReplyServer(layers.upload)
    with _client(server) as client:
        sync = ReplicaSyncClient(client, "field_ops")
        with _open_store(path) as store:
            store.queue_edit(REPLICA, _add("first"))
            with pytest.raises(HonuaTransportError):
                sync.push_edits(REPLICA, store=store)
        with _open_store(path) as reopened:
            reopened.queue_edit(REPLICA, _add("second"))
            reopened.save_replica(
                LocalReplicaState(replica_id=REPLICA, service_id="field_ops", replica_name="t", server_gen=14)
            )
            assert sync.push_edits(REPLICA, store=reopened).applied_adds == 2
    assert layers.names() == ["first", "second"]
    assert server.keys[0] == server.keys[1] != server.keys[2]
    assert server.bodies[0] == server.bodies[1]


@pytest.mark.parametrize("status", [408, 409, 429, 500, 503])
def test_an_undecided_answer_keeps_the_request_and_its_key(status: int) -> None:
    keys: list[str | None] = []

    def answer(request: httpx.Request) -> httpx.Response:
        keys.append(request.headers.get("Idempotency-Key"))
        return httpx.Response(status, json={"error": {"code": status, "message": "not now"}})

    with _client(answer) as client, _open_store() as store:
        sync = ReplicaSyncClient(client, "field_ops")
        store.queue_edit(REPLICA, _add("hydrant"))
        for _ in range(2):
            with pytest.raises(HonuaHttpError):
                sync.push_edits(REPLICA, store=store)
        (edit,) = store.list_pending_edits(REPLICA)
        with pytest.raises(HonuaReplicaSyncError, match="outcome"):
            store.clear_pending_edits(REPLICA, [edit.edit_id])
        assert store.clear_pending_edits(REPLICA) == 1
        assert store.next_upload(REPLICA) is None
    assert keys[0] is not None
    assert keys[0] == keys[1]


def _refusal(status: int, message: str = "refused") -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": status, "message": message}})


class _RefusesResends:
    """Applies the first upload, loses the reply, and refuses the next requests before it looks at the key."""

    def __init__(self, layers: _Layers, *refusals: httpx.Response) -> None:
        self.uploads = LostReplyServer(layers.upload)
        self._refusals = list(refusals)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.uploads.keys and self._refusals:
            return self._refusals.pop(0)
        return self.uploads(request)


@pytest.mark.parametrize(
    "refusal",
    [
        _refusal(401),
        _refusal(403),
        httpx.Response(200, json={"error": {"code": 498, "message": "Invalid token"}}),
        _refusal(404, "Replica 'rep-1' not found."),
        _refusal(400, "Sync is not enabled for this service."),
    ],
    ids=["401", "403", "498", "404", "sync-disabled"],
)
def test_a_refused_resend_does_not_free_edits_that_may_be_applied(refusal: httpx.Response) -> None:
    layers = _Layers()
    server = _RefusesResends(layers, refusal)
    with _client(server) as client, _open_store() as store:
        sync = ReplicaSyncClient(client, "field_ops")
        store.queue_edit(REPLICA, _add("hydrant"))
        with pytest.raises(HonuaTransportError):
            sync.push_edits(REPLICA, store=store)
        with pytest.raises(HonuaHttpError):
            sync.push_edits(REPLICA, store=store)
        (edit,) = store.list_pending_edits(REPLICA)
        with pytest.raises(HonuaReplicaSyncError, match="outcome"):
            store.clear_pending_edits(REPLICA, [edit.edit_id])
        assert sync.push_edits(REPLICA, store=store).applied_adds == 1
        assert store.list_pending_edits(REPLICA) == ()
    assert layers.names() == ["hydrant"]
    assert server.uploads.keys[0] == server.uploads.keys[1]


async def test_a_refused_resend_of_the_async_client_keeps_the_key() -> None:
    layers = _Layers()
    transport = httpx.MockTransport(_RefusesResends(layers, _refusal(401)))
    async with AsyncHonuaClient("http://example.test", transport=transport) as client:
        with _open_store() as store:
            sync = AsyncReplicaSyncClient(client, "field_ops")
            store.queue_edit(REPLICA, _add("hydrant"))
            for expected in (HonuaTransportError, HonuaHttpError):
                with pytest.raises(expected):
                    await sync.push_edits(REPLICA, store=store)
            assert (await sync.push_edits(REPLICA, store=store)).success
    assert layers.names() == ["hydrant"]


def test_a_refusal_after_a_retry_by_the_transport_keeps_the_key() -> None:
    layers = _Layers()
    transport = RetryTransport(
        httpx.MockTransport(_RefusesResends(layers, _refusal(401))),
        retry_methods=frozenset({"POST"}),
        backoff_initial=0,
        jitter=False,
    )
    with HonuaClient("http://example.test", transport=transport) as client, _open_store() as store:
        sync = ReplicaSyncClient(client, "field_ops")
        store.queue_edit(REPLICA, _add("hydrant"))
        with pytest.raises(HonuaHttpError) as refused:
            sync.push_edits(REPLICA, store=store)
        assert refused.value.retries == 1
        assert sync.push_edits(REPLICA, store=store).success
    assert layers.names() == ["hydrant"]


@pytest.mark.parametrize("status", [401, 403, 404])
def test_a_refusal_of_the_first_attempt_frees_the_edits(status: int) -> None:
    with _client(lambda _: _refusal(status)) as client, _open_store() as store:
        store.queue_edit(REPLICA, _add("hydrant"))
        with pytest.raises(HonuaHttpError):
            ReplicaSyncClient(client, "field_ops").push_edits(REPLICA, store=store)
        (edit,) = store.list_pending_edits(REPLICA)
        assert store.clear_pending_edits(REPLICA, [edit.edit_id]) == 1


@pytest.mark.parametrize(
    "refusal",
    [
        _refusal(400, "Uploaded replica edits failed to apply."),
        _refusal(400, "Uploaded replica edits exceed the maximum of 1 features per operation."),
        _refusal(413, "Request body too large."),
    ],
    ids=["not-applied", "too-many-edits", "body-too-large"],
)
def test_a_resend_refused_for_its_content_frees_the_edits(refusal: httpx.Response) -> None:
    attempts = [httpx.Response(503), refusal]
    with _client(lambda _: attempts.pop(0)) as client, _open_store() as store:
        sync = ReplicaSyncClient(client, "field_ops")
        store.queue_edit(REPLICA, _add("hydrant"))
        for _ in range(2):
            with pytest.raises(HonuaHttpError):
                sync.push_edits(REPLICA, store=store)
        (edit,) = store.list_pending_edits(REPLICA)
        assert store.clear_pending_edits(REPLICA, [edit.edit_id]) == 1


@pytest.mark.parametrize("http_status", [200, 400])
def test_a_refused_request_leaves_the_edits_free_to_change(http_status: int) -> None:
    bodies: list[str] = []
    keys: list[str | None] = []

    def refuse(request: httpx.Request) -> httpx.Response:
        bodies.append(_form(request)["edits"])
        keys.append(request.headers.get("Idempotency-Key"))
        return httpx.Response(http_status, json={"error": {"code": 400, "message": "unknown field"}})

    with _client(refuse) as client, _open_store() as store:
        sync = ReplicaSyncClient(client, "field_ops")
        store.queue_edit(REPLICA, _add("bad"))
        with pytest.raises(HonuaHttpError, match="unknown field"):
            sync.push_edits(REPLICA, store=store)
        (edit,) = store.list_pending_edits(REPLICA)
        assert edit.payload == {"attributes": {"name": "bad"}}
        assert store.clear_pending_edits(REPLICA, [edit.edit_id]) == 1
        store.queue_edit(REPLICA, _add("good"))
        with pytest.raises(HonuaHttpError):
            sync.push_edits(REPLICA, store=store)
    assert "good" in bodies[1]
    assert "bad" not in bodies[1]
    assert keys[0] != keys[1]


def test_a_request_holds_one_layer_and_uses_one_feature_envelope() -> None:
    layers = _Layers()
    with _client(LostReplyServer(layers.upload, lost_replies=0)) as client, _open_store() as store:
        for name, layer_id in (("a", 0), ("b", 1), ("c", 0)):
            store.queue_edit(REPLICA, _add(name, layer_id))
        store.queue_edit(REPLICA, LocalEditDraft(0, "delete", object_id=7))
        planned = store.build_pending_layer_edits(REPLICA)
        result = ReplicaSyncClient(client, "field_ops").push_edits(REPLICA, store=store)
    assert [entry.layer_id for entry in planned] == [0, 1]
    assert [set(entry) for entry in layers.uploads] == [{"id", "features"}, {"id", "features"}]
    assert layers.uploads[0]["features"]["deleteIds"] == [7]
    assert (layers.names(0), layers.names(1)) == (["a", "c"], ["b"])
    assert (result.success, result.applied_adds, result.applied_deletes) == (True, 3, 1)


def test_an_empty_queue_sends_nothing() -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"unexpected request to {request.url}")

    with _client(fail) as client, _open_store() as store:
        assert ReplicaSyncClient(client, "field_ops").push_edits(REPLICA, store=store).success


def test_explicit_edits_take_a_caller_key() -> None:
    layers = _Layers()
    server = LostReplyServer(layers.upload, lost_replies=0)
    edits = [ReplicaLayerEdits(0, adds=[{"attributes": {"name": "x"}}])]
    options = SynchronizeReplicaOptions(REPLICA, sync_direction="upload", edits=edits, idempotency_key="caller-key")
    with _client(server) as client:
        ReplicaSyncClient(client, "field_ops").synchronize(options)
    assert server.keys == ["caller-key"]


def test_a_store_file_from_an_earlier_release_opens_with_its_queue(tmp_path: Path) -> None:
    path = tmp_path / "old.sqlite"
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE pending_edits (edit_id INTEGER PRIMARY KEY AUTOINCREMENT, replica_id TEXT NOT NULL,"
        " layer_id INTEGER NOT NULL, operation TEXT NOT NULL, object_id INTEGER, payload_json TEXT,"
        " created_at INTEGER NOT NULL)"
    )
    connection.execute(
        "INSERT INTO pending_edits (replica_id, layer_id, operation, payload_json, created_at)"
        """ VALUES ('rep-1', 0, 'add', '{"attributes":{"name":"old"}}', 1)"""
    )
    connection.commit()
    connection.close()
    layers = _Layers()
    uploads = LostReplyServer(layers.upload, lost_replies=0)

    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"objectIdField": "OBJECTID"}) if request.method == "GET" else uploads(request)

    with _client(answer) as client, LocalReplicaStore(path) as store:
        assert ReplicaSyncClient(client, "field_ops").push_edits(REPLICA, store=store).applied_adds == 1
    assert layers.names() == ["old"]
