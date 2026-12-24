"""What a local copy says about how much of the server's data it holds, and what an upload says about it."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from honua_sdk import HonuaClient, HonuaHttpError
from honua_sdk.protocols.replica_sync import (
    CreateReplicaOptions,
    LocalEditDraft,
    LocalReplicaStore,
    ReplicaLayerEdits,
    ReplicaSyncClient,
)

from _replica_server import OBJECT_ID_FIELD, REPLICA, download_window, feature

_CREATED = {
    "replicaID": REPLICA,
    "replicaName": "tablet",
    "serverGen": 10,
    "layers": [{"id": 0, "serverGen": 10, "features": [feature(1, "first")]}],
}
_PER_LAYER = {
    **_CREATED,
    "syncModel": "perLayer",
    "serverGen": None,
    "layerServerGens": [
        {"id": 0, "serverGen": 12, "serverSibGen": 0},
        {"id": 1, "serverGen": 10, "serverSibGen": 0},
    ],
}


class Server:
    """Answers with the given replies in turn, and keeps the forms that were sent."""

    def __init__(self) -> None:
        self.replies: list[dict[str, Any] | httpx.Response] = []
        self.forms: list[dict[str, str]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"objectIdField": OBJECT_ID_FIELD})
        self.forms.append({name: values[0] for name, values in parse_qs(request.content.decode()).items()})
        reply = self.replies.pop(0)
        return reply if isinstance(reply, httpx.Response) else httpx.Response(200, json=reply)


@pytest.fixture
def server() -> Server:
    return Server()


@pytest.fixture
def store() -> Iterator[LocalReplicaStore]:
    with LocalReplicaStore() as opened:
        yield opened


@pytest.fixture
def sync(server: Server) -> Iterator[ReplicaSyncClient]:
    with HonuaClient("https://example.test", transport=httpx.MockTransport(server), max_retries=0) as client:
        yield client.replica_sync("field")


def _is_partial(store: LocalReplicaStore) -> bool:
    state = store.get_replica(REPLICA)
    assert state is not None
    return state.is_partial


def test_a_first_copy_that_was_cut_short_is_partial_until_a_pull_completes_it(
    server: Server, store: LocalReplicaStore, sync: ReplicaSyncClient
) -> None:
    server.replies = [
        {**_CREATED, "exceededTransferLimit": True},
        download_window(11, {2: "second"}, exceededTransferLimit=True),
        httpx.Response(503),
        download_window(11, {2: "second"}, exceededTransferLimit=True),
        download_window(12, {3: "third"}),
    ]
    sync.create_replica(CreateReplicaOptions("tablet", layers=[0]), store)
    assert _is_partial(store)

    with pytest.raises(HonuaHttpError):
        sync.pull_changes(REPLICA, store)
    assert _is_partial(store)

    sync.pull_changes(REPLICA, store)

    assert not _is_partial(store)
    assert [row.object_id for row in store.list_features(REPLICA, 0)] == [1, 2, 3]


def test_a_complete_first_copy_is_not_partial(
    server: Server, store: LocalReplicaStore, sync: ReplicaSyncClient
) -> None:
    server.replies = [dict(_CREATED)]
    sync.create_replica(CreateReplicaOptions("tablet", layers=[0]), store)

    assert not _is_partial(store)


@pytest.mark.parametrize("source", ["queue", "explicit edits"])
def test_a_per_layer_replica_uploads_with_its_position(
    server: Server, store: LocalReplicaStore, source: str
) -> None:
    server.replies = [
        dict(_PER_LAYER),
        {"success": True, "replicaID": REPLICA, "syncDirection": "upload", "appliedUpdates": 1},
    ]
    renamed = {"attributes": {OBJECT_ID_FIELD: 1, "name": "renamed"}}

    with HonuaClient("https://example.test", transport=httpx.MockTransport(server)) as client:
        sync = client.replica_sync("field")
        sync.create_replica(CreateReplicaOptions("tablet", layers=[0, 1], sync_model="perLayer"), store)
        if source == "queue":
            store.queue_edit(REPLICA, LocalEditDraft(0, "update", 1, renamed))
            sync.push_edits(REPLICA, store=store)
        else:
            sync.push_edits(REPLICA, [ReplicaLayerEdits(0, updates=(renamed,))], store)

    upload = server.forms[-1]
    assert json.loads(upload["edits"])[0]["id"] == 0
    assert upload["replicaServerGen"] == "10"
