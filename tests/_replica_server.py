"""An in-memory FeatureServer that applies replica uploads and serves download windows."""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from honua_sdk import HonuaClient, HonuaHttpError
from honua_sdk.protocols.replica_sync import (
    CreateReplicaOptions,
    LocalEditDraft,
    LocalReplicaStore,
    ReplicaConflictRecord,
)

REPLICA = "rep-1"
OBJECT_ID_FIELD = "station_id"


def feature(object_id: int, name: str) -> dict[str, Any]:
    """A row whose ``id`` and ``fid`` attributes are ordinary fields, not the object ID."""
    return {"attributes": {"id": 900, "fid": 901, OBJECT_ID_FIELD: object_id, "name": name}}


class ReplicaServer:
    """Applies adds, then updates, then deletes of an upload, as the FeatureServer does."""

    def __init__(self, rows: Mapping[int, str] | None = None) -> None:
        self.rows = dict(rows or {})
        self.uploads: list[dict[str, Any]] = []
        self.downloads: list[dict[str, str]] = []
        self.windows: list[dict[str, Any] | httpx.Response] = []
        self.kept_by_server: set[int] = set()
        self.refused_names: set[str] = set()
        self.upload_reply: dict[str, Any] = {}
        self.loses_replies = False
        self._replies: dict[str, dict[str, Any]] = {}
        self.generation = 10
        self._next_id = 100

    def __call__(self, request: httpx.Request) -> httpx.Response:
        operation = request.url.path.rsplit("/", 1)[-1]
        if operation.isdigit():
            return httpx.Response(200, json={"id": int(operation), "objectIdField": OBJECT_ID_FIELD})
        form = {name: values[0] for name, values in parse_qs(request.content.decode()).items()}
        if operation == "createReplica":
            return httpx.Response(200, json=self._create(form))
        if form["syncDirection"] == "upload":
            return self._answer_once(request.headers.get("Idempotency-Key"), json.loads(form["edits"]))
        self.downloads.append(form)
        window = self.windows.pop(0)
        return window if isinstance(window, httpx.Response) else httpx.Response(200, json=window)

    def _answer_once(self, key: str | None, entries: Sequence[dict[str, Any]]) -> httpx.Response:
        """Apply an upload, or repeat the reply to one that was applied under the same key."""
        reply = self._replies.get(key) if key is not None else None
        if reply is None:
            reply = self._upload(entries)
            if key is not None:
                self._replies[key] = reply
        return httpx.Response(504) if self.loses_replies else httpx.Response(200, json=reply)

    def _create(self, form: Mapping[str, str]) -> dict[str, Any]:
        snapshot = [feature(object_id, name) for object_id, name in self.rows.items()]
        return {
            "replicaID": REPLICA,
            "replicaName": form["replicaName"],
            "syncModel": form["syncModel"],
            "serverGen": self.generation,
            "layers": [{"id": 0, "serverGen": self.generation, "features": snapshot}],
        }

    def _upload(self, entries: Sequence[dict[str, Any]]) -> dict[str, Any]:
        self.uploads.extend(entries)
        add_results: list[dict[str, Any]] = []
        conflicts: list[dict[str, Any]] = []
        applied = {"adds": 0, "updates": 0, "deletes": 0}
        for entry in entries:
            features = entry["features"]
            adds, updates = features.get("adds", []), features.get("updates", [])
            for add in adds:
                if add["attributes"]["name"] in self.refused_names:
                    add_results.append({"success": False, "error": {"code": 1000, "description": "name is taken"}})
                    continue
                self._next_id += 1
                self.rows[self._next_id] = add["attributes"]["name"]
                add_results.append({"objectId": self._next_id, "success": True})
                applied["adds"] += 1
            changes = [("updates", item["attributes"][OBJECT_ID_FIELD], item["attributes"]) for item in updates]
            changes += [("deletes", object_id, {}) for object_id in features.get("deleteIds", [])]
            for slot, (operation, object_id, attributes) in enumerate(changes, start=len(adds)):
                if object_id in self.kept_by_server:
                    conflicts.append(
                        {"layerId": entry["id"], "objectId": object_id, "conflictType": 1, "applied": False, "editIndex": slot}
                    )
                elif object_id in self.rows:
                    applied[operation] += 1
                    if operation == "updates":
                        self.rows[object_id] = attributes.get("name", self.rows[object_id])
                    else:
                        del self.rows[object_id]
        return {
            "success": True,
            "replicaID": REPLICA,
            "syncDirection": "upload",
            "serverGen": self.generation,
            "appliedAdds": applied["adds"],
            "appliedUpdates": applied["updates"],
            "appliedDeletes": applied["deletes"],
            "editResults": [{"id": 0, "addResults": add_results}] if add_results else [],
            "conflicts": conflicts,
            **self.upload_reply,
        }


def download_window(server_gen: int | None, names: Mapping[int, str], **reply: Any) -> dict[str, Any]:
    """One reply to a download that carries *names* as updated rows."""
    return {
        "success": True,
        "replicaID": REPLICA,
        "syncDirection": "download",
        "serverGen": server_gen,
        "edits": [{"id": 0, "updateFeatures": [feature(object_id, name) for object_id, name in names.items()]}],
        **reply,
    }


class SharedReplica:
    """A replica of two rows with one queued edit of row 1, which another user changes at the server."""

    def __init__(self, server: ReplicaServer, client: HonuaClient, store: LocalReplicaStore) -> None:
        self.server = server
        self.sync = client.replica_sync("field")
        self.store = store
        self._generation = 10

    def queue(self, name: str, object_id: int = 1) -> None:
        payload = {"attributes": {"name": name}}
        self.store.queue_edit(REPLICA, LocalEditDraft(0, "update", object_id=object_id, payload=payload))

    def pull(self, *changes: dict[str, Any], **reply: Any) -> None:
        for change in changes:
            for row in change.get("updateFeatures", []):
                self.server.rows[row["attributes"][OBJECT_ID_FIELD]] = row["attributes"]["name"]
            for object_id in change.get("deleteIds", []):
                self.server.rows.pop(object_id, None)
        self._generation += 1
        edits = [{"id": 0, **change} for change in changes]
        self.server.windows.append(download_window(self._generation, {}, edits=edits, **reply))
        self.sync.pull_changes(REPLICA, self.store)

    def push(self, conflict_handling: Any = "manualReview") -> Any:
        return self.sync.push_edits(REPLICA, store=self.store, conflict_handling=conflict_handling)

    def push_and_lose_the_reply(self, conflict_handling: Any = "manualReview") -> None:
        """Push so that the server applies the edits, but the reply is lost."""
        self.server.loses_replies = True
        with pytest.raises(HonuaHttpError):
            self.push(conflict_handling)
        self.server.loses_replies = False

    def open_conflicts(self) -> tuple[ReplicaConflictRecord, ...]:
        return self.store.list_conflicts(REPLICA, status="open")


@contextmanager
def shared_replica(path: Path) -> Iterator[SharedReplica]:
    """Yield a :class:`SharedReplica` whose store is the file *path*."""
    server = ReplicaServer({1: "first", 2: "second"})
    with (
        HonuaClient("https://example.test", transport=httpx.MockTransport(server), max_retries=0) as client,
        LocalReplicaStore(path) as store,
    ):
        shared = SharedReplica(server, client, store)
        shared.sync.create_replica(CreateReplicaOptions("tablet", layers=[0]), store)
        yield shared
