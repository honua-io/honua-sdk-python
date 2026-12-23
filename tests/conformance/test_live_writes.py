"""Writes change the rows they name, leave every other row alone and are made once when a reply is lost."""

from __future__ import annotations

import inspect
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaError
from honua_sdk._async_retry import AsyncRetryTransport
from honua_sdk._retry import RetryTransport
from honua_sdk.errors import HonuaTransportError
from honua_sdk.protocols.replica_sync import CreateReplicaOptions, LocalEditDraft, LocalReplicaStore
from live_layers import (
    ATTACHMENT_LAYER,
    GEOSERVICES,
    GRPC,
    SCRATCH_LAYER,
    ask_server,
    client_options,
    open_layer,
    server_count,
)
from scripts._conformance import ConformanceTarget

pytestmark = [pytest.mark.integration, pytest.mark.conformance, pytest.mark.anyio]

UNTOUCHED = "active"
MISSING_ID = 999_999_999
RETRIED_METHODS = frozenset({"GET", "POST"})
SERVICE, LAYER = SCRATCH_LAYER.service_id, SCRATCH_LAYER.index

with_each_client = pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
over_each_batch_protocol = pytest.mark.parametrize("protocol", [GEOSERVICES, GRPC])


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def _done(call: Any) -> Any:
    return await call if inspect.isawaitable(call) else call


@asynccontextmanager
async def _open_client(target: ConformanceTarget, client_type: type[Any], **options: Any) -> AsyncIterator[Any]:
    client = client_type(target.base_url, **client_options(target), **options)
    try:
        yield client
    finally:
        await _done(client.close())


@dataclass(frozen=True, slots=True)
class ScratchRows:
    """The rows of one test, which carry its marker. What the server holds is read without the SDK."""

    target: ConformanceTarget
    marker: str

    def open_client(self, client_type: type[Any], **options: Any) -> AbstractAsyncContextManager[Any]:
        return _open_client(self.target, client_type, **options)

    def layer(self, client: Any, protocol: str = GEOSERVICES) -> Any:
        return open_layer(client, protocol, SCRATCH_LAYER)

    def feature(self, suffix: str = "") -> dict[str, Any]:
        attributes = {"name": f"{self.marker} {suffix}".strip(), "status": UNTOUCHED}
        return {"attributes": attributes, "geometry": {"x": -122.45, "y": 37.75}}

    def seed(self, count: int) -> list[int]:
        with HonuaClient(self.target.base_url, **client_options(self.target)) as client:
            result = self.layer(client).apply_edits(adds=[self.feature(str(number)) for number in range(count)])
        assert result.all_succeeded, result
        return [int(item.object_id) for item in result.add_results]

    def statuses(self) -> dict[int, str]:
        params = {"where": f"name LIKE '{self.marker}%'", "outFields": "objectid,status", "returnGeometry": "false"}
        rows = [row["attributes"] for row in ask_server(self.target, SCRATCH_LAYER, params)["features"]]
        return {int(row["objectid"]): row["status"] for row in rows}


@pytest.fixture
def rows(conformance_target: ConformanceTarget) -> Iterator[ScratchRows]:
    seeded_count = server_count(conformance_target, SCRATCH_LAYER)
    scratch = ScratchRows(conformance_target, f"sdk-write-{uuid.uuid4().hex}")
    yield scratch
    if leftovers := list(scratch.statuses()):
        with HonuaClient(conformance_target.base_url, **client_options(conformance_target)) as client:
            assert scratch.layer(client).apply_edits(deletes=leftovers).all_succeeded
    assert server_count(conformance_target, SCRATCH_LAYER) == seeded_count


class _LostReply(httpx.HTTPTransport):
    """Sends every request on, and drops the reply to the first POST whose path ends with *operation*."""

    def __init__(self, operation: str) -> None:
        super().__init__()
        self._operation = operation
        self.keys: list[str | None] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        response = super().handle_request(request)
        if self.loses(request):
            response.read()
            response.close()
            raise httpx.ReadError("the reply was lost", request=request)
        return response

    def loses(self, request: httpx.Request) -> bool:
        if not request.url.path.endswith(self._operation):
            return False
        self.keys.append(request.headers.get("Idempotency-Key"))
        return len(self.keys) == 1


class _AsyncLostReply(httpx.AsyncHTTPTransport):
    def __init__(self, operation: str) -> None:
        super().__init__()
        self._replies = _LostReply(operation)

    @property
    def keys(self) -> list[str | None]:
        return self._replies.keys

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        response = await super().handle_async_request(request)
        if self._replies.loses(request):
            await response.aread()
            await response.aclose()
            raise httpx.ReadError("the reply was lost", request=request)
        return response


def _losing_one_reply(client_type: type[Any], operation: str, **retry_options: Any) -> tuple[Any, Any]:
    """Return a transport that loses one reply, and the retrying transport around it."""
    if client_type is AsyncHonuaClient:
        async_lossy = _AsyncLostReply(operation)
        return async_lossy, AsyncRetryTransport(async_lossy, backoff_initial=0, **retry_options)
    lossy = _LostReply(operation)
    return lossy, RetryTransport(lossy, backoff_initial=0, **retry_options)


@with_each_client
@over_each_batch_protocol
async def test_an_update_and_a_delete_change_only_the_rows_they_name(
    client_type: type[Any], protocol: str, rows: ScratchRows
) -> None:
    updated, deleted, *others = rows.seed(5)
    async with rows.open_client(client_type) as client:
        update = {"attributes": {"objectid": updated, "status": "closed"}}
        result = await _done(rows.layer(client, protocol).apply_edits(updates=[update], deletes=[deleted]))
    assert result.all_succeeded
    assert rows.statuses() == {updated: "closed", **dict.fromkeys(others, UNTOUCHED)}


@with_each_client
@over_each_batch_protocol
async def test_an_empty_id_list_selects_and_deletes_nothing(
    client_type: type[Any], protocol: str, rows: ScratchRows
) -> None:
    ids = rows.seed(3)
    async with rows.open_client(client_type) as client:
        layer = rows.layer(client, protocol)
        selected = await _done(layer.query(ids=[]))
        result = await _done(layer.apply_edits(updates=[], deletes=[feature.id for feature in selected.features]))
    assert (selected.features, result.delete_results, result.error) == ((), (), None)
    assert rows.statuses() == dict.fromkeys(ids, UNTOUCHED)


@with_each_client
async def test_an_attachment_belongs_to_its_own_row(
    client_type: type[Any], conformance_target: ConformanceTarget, tmp_path: Path
) -> None:
    service_id, layer_id = ATTACHMENT_LAYER.service_id, ATTACHMENT_LAYER.index
    with_file, without_file, *_ = ask_server(conformance_target, ATTACHMENT_LAYER, {"returnIdsOnly": "true"})["objectIds"]
    content = b"0123456789abcdef" * 4096
    upload = tmp_path / "survey.txt"
    upload.write_bytes(content)
    async with _open_client(conformance_target, client_type) as client:
        service = client.feature_server(service_id)
        before = {row: await _done(service.list_attachments(layer_id, row)) for row in (with_file, without_file)}
        added = await _done(service.add_attachment(layer_id, with_file, upload, content_type="text/plain"))
        listed = {info.object_id: info for info in await _done(service.list_attachments(layer_id, with_file))}
        assert listed.keys() == {info.object_id for info in before[with_file]} | {added.object_id}
        assert listed[added.object_id].size == len(content)
        assert await _done(service.list_attachments(layer_id, without_file)) == before[without_file]
        downloaded = await _done(service.download_attachment(layer_id, with_file, added.object_id))
        assert downloaded.content == content
        (deleted,) = await _done(service.delete_attachment(layer_id, with_file, added.object_id))
        assert deleted.success
        assert await _done(service.list_attachments(layer_id, with_file)) == before[with_file]


@with_each_client
@pytest.mark.parametrize("key", ["automatic", "supplied"])
async def test_a_retried_add_makes_one_row_when_its_reply_is_lost(
    client_type: type[Any], key: str, rows: ScratchRows
) -> None:
    (other,) = rows.seed(1)
    retried = {"retry_methods": RETRIED_METHODS} if key == "automatic" else {}
    options = {"idempotency_key": uuid.uuid4().hex} if key == "supplied" else {}
    lossy, transport = _losing_one_reply(client_type, "applyEdits", **retried)
    async with rows.open_client(client_type, transport=transport) as client:
        result = await _done(rows.layer(client).apply_edits(adds=[rows.feature("new")], **options))
    (added,) = result.add_results
    assert rows.statuses() == {other: UNTOUCHED, int(added.object_id): UNTOUCHED}
    assert len(lossy.keys) == 2
    assert None not in lossy.keys
    assert len(set(lossy.keys)) == 1


@with_each_client
async def test_an_add_without_a_key_is_sent_once(client_type: type[Any], rows: ScratchRows) -> None:
    lossy, transport = _losing_one_reply(client_type, "applyEdits")
    async with rows.open_client(client_type, transport=transport) as client:
        with pytest.raises(HonuaTransportError):
            await _done(rows.layer(client).apply_edits(adds=[rows.feature()]))
    assert lossy.keys == [None]
    assert len(rows.statuses()) == 1


@asynccontextmanager
async def _downloaded_replica(client: Any) -> AsyncIterator[tuple[Any, LocalReplicaStore, str]]:
    sync = client.replica_sync(SERVICE)
    with LocalReplicaStore() as store:
        options = CreateReplicaOptions(replica_name=f"live-{uuid.uuid4().hex[:12]}", layers=[LAYER])
        created = await _done(sync.create_replica(options, store))
        try:
            yield sync, store, created.replica_id
        finally:
            await _done(sync.unregister_replica(created.replica_id))


@with_each_client
async def test_a_repeated_offline_push_makes_one_row(client_type: type[Any], rows: ScratchRows) -> None:
    changed, other = rows.seed(2)
    lossy, transport = _losing_one_reply(client_type, "synchronizeReplica")
    async with (
        rows.open_client(client_type, transport=transport) as client,
        _downloaded_replica(client) as (sync, store, replica_id),
    ):
        store.queue_edit(replica_id, LocalEditDraft(LAYER, "add", -1, rows.feature("offline")))
        update = {"attributes": {"objectid": changed, "status": "closed"}}
        store.queue_edit(replica_id, LocalEditDraft(LAYER, "update", changed, update))
        with pytest.raises(HonuaTransportError):
            await _done(sync.push_edits(replica_id, store=store))
        assert (await _done(sync.push_edits(replica_id, store=store))).success
        assert store.list_pending_edits(replica_id) == ()
        await _done(sync.push_edits(replica_id, store=store))
    statuses = rows.statuses()
    assert (len(statuses), statuses[changed], statuses[other]) == (3, "closed", UNTOUCHED)
    assert len(set(lossy.keys)) == 1


@with_each_client
async def test_one_bad_offline_edit_is_set_aside(client_type: type[Any], rows: ScratchRows) -> None:
    *changed, deleted, other = rows.seed(5)
    async with (
        rows.open_client(client_type) as client,
        _downloaded_replica(client) as (sync, store, replica_id),
    ):
        for object_id in (changed[0], MISSING_ID, *changed[1:]):
            update = {"attributes": {"objectid": object_id, "status": "closed"}}
            store.queue_edit(replica_id, LocalEditDraft(LAYER, "update", object_id, update))
        store.queue_edit(replica_id, LocalEditDraft(LAYER, "delete", deleted))
        result = await _done(sync.push_edits(replica_id, store=store))
        (waiting,) = store.list_pending_edits(replica_id)
    assert (result.success, waiting.object_id, waiting.rejection is None) == (False, MISSING_ID, False)
    assert rows.statuses() == {**dict.fromkeys(changed, "closed"), other: UNTOUCHED}


@with_each_client
@over_each_batch_protocol
async def test_a_refused_batch_changes_no_row(client_type: type[Any], protocol: str, rows: ScratchRows) -> None:
    ids = rows.seed(2)
    updates = [{"attributes": {"objectid": object_id, "status": "closed"}} for object_id in (ids[0], MISSING_ID)]
    async with rows.open_client(client_type) as client:
        try:
            result = await _done(rows.layer(client, protocol).apply_edits(updates=updates))
        except HonuaError:
            pass
        else:
            assert not result.all_succeeded
    assert rows.statuses() == dict.fromkeys(ids, UNTOUCHED)
