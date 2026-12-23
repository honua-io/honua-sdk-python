"""One queued edit that the server cannot apply is set aside, and every other edit still arrives."""

from __future__ import annotations

import inspect
import json
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from _replica_server import OBJECT_ID_FIELD, REPLICA, ReplicaServer
from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.errors import HonuaHttpError
from honua_sdk.protocols.replica_sync import CreateReplicaOptions, LocalEditDraft, LocalReplicaStore

pytestmark = pytest.mark.anyio

MISSING_ID = 999


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class _StrictServer(ReplicaServer):
    """Undoes a whole upload that updates a missing row, and answers with the reason, as the FeatureServer does."""

    refusal = f"Uploaded replica edits failed to apply. Layer 0: update objectId {MISSING_ID}: Feature not found (code 1002)"
    refusals = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("synchronizeReplica"):
            (entry,) = json.loads(parse_qs(request.content.decode())["edits"][0])
            updated = {item["attributes"][OBJECT_ID_FIELD] for item in entry["features"].get("updates", [])}
            if not updated <= self.rows.keys():
                self.refusals += 1
                return httpx.Response(200, json={"error": {"code": 400, "message": self.refusal}})
        return super().__call__(request)


def _sync(client_type: type[Any], server: ReplicaServer) -> Any:
    return client_type("http://example.test", transport=httpx.MockTransport(server)).replica_sync("field_ops")


async def _push(sync: Any, store: LocalReplicaStore, updated_ids: list[int]) -> Any:

    async def finished(call: Any) -> Any:
        return await call if inspect.isawaitable(call) else call

    await finished(sync.create_replica(CreateReplicaOptions("tablet", layers=[0]), store))
    for object_id in updated_ids:
        attributes = {OBJECT_ID_FIELD: object_id, "name": "inspected"}
        store.queue_edit(REPLICA, LocalEditDraft(0, "update", object_id, {"attributes": attributes}))
    return await finished(sync.push_edits(REPLICA, store=store))


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
@pytest.mark.parametrize("position", [0, 20, 40])
async def test_every_other_edit_is_applied_by_one_push(client_type: type[Any], position: int) -> None:
    ids = list(range(1, 41))
    server = _StrictServer(dict.fromkeys(ids, "old"))
    with LocalReplicaStore() as store:
        result = await _push(_sync(client_type, server), store, [*ids[:position], MISSING_ID, *ids[position:]])
        (waiting,) = store.list_pending_edits(REPLICA)
    assert server.rows == dict.fromkeys(ids, "inspected")
    assert waiting.object_id == MISSING_ID
    assert "Feature not found" in str(waiting.rejection)
    assert not waiting.outcome_unknown
    assert (result.success, result.applied_updates) == (False, len(ids))
    assert server.refusals <= 7, "the bad edit is found by halving the request"


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
async def test_a_later_edit_of_the_rejected_feature_waits_with_it(client_type: type[Any]) -> None:
    server = _StrictServer({1: "old"})
    with LocalReplicaStore() as store:
        await _push(_sync(client_type, server), store, [MISSING_ID, MISSING_ID, 1])
        waiting = store.list_pending_edits(REPLICA)
    assert server.rows == {1: "inspected"}
    assert [(edit.object_id, edit.rejection is not None) for edit in waiting] == [(MISSING_ID, True)] * 2


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
@pytest.mark.parametrize(
    "refusal",
    ["Replica is not registered.", "Uploaded replica edits failed to apply. Layer 0: the layer is not registered for edits"],
)
async def test_a_request_refused_for_another_reason_rejects_no_edit(client_type: type[Any], refusal: str) -> None:
    server = _StrictServer({1: "old"})
    server.refusal = refusal
    with LocalReplicaStore() as store:
        with pytest.raises(HonuaHttpError, match="not registered"):
            await _push(_sync(client_type, server), store, [MISSING_ID, 1])
        assert server.refusals == 1
        assert [edit.rejection for edit in store.list_pending_edits(REPLICA)] == [None, None]
