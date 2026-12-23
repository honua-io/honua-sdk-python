"""An in-memory FeatureServer that applies replica uploads and serves download windows."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import parse_qs

import httpx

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
            return httpx.Response(200, json=self._upload(json.loads(form["edits"])))
        self.downloads.append(form)
        window = self.windows.pop(0)
        return window if isinstance(window, httpx.Response) else httpx.Response(200, json=window)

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
