"""A FeatureServer layer backed by SQLite, so filters and edits really apply."""

from __future__ import annotations

import json
import sqlite3
from urllib.parse import parse_qsl

import honua_gp
import httpx

LAYER_URI = "honua://services/assets/0"
_SERVICE = "/rest/services/assets/FeatureServer"
_PAGE_SIZE = 1000
_WHERE_LIMIT = 4000


class LayerServer:
    """Layer 0 of service ``assets``: ``OBJECTID``, ``kind`` and ``state`` at ``(OBJECTID, 0)``."""

    def __init__(self, rows: list[tuple[int, str, str]]) -> None:
        self._table = sqlite3.connect(":memory:")
        self._table.execute("CREATE TABLE layer (OBJECTID INTEGER PRIMARY KEY, kind TEXT, state TEXT)")
        self._table.executemany("INSERT INTO layer VALUES (?, ?, ?)", rows)
        self.queries: list[dict[str, str]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == _SERVICE:
            return httpx.Response(200, json={"layers": [{"id": 0, "name": "assets"}]})
        if path == f"{_SERVICE}/0":
            return httpx.Response(
                200,
                json={
                    "id": 0,
                    "fields": [
                        {"name": "OBJECTID", "type": "esriFieldTypeOID"},
                        {"name": "kind", "type": "esriFieldTypeString"},
                        {"name": "state", "type": "esriFieldTypeString"},
                    ],
                },
            )
        if path == f"{_SERVICE}/0/query":
            encoded = request.content.decode() if request.method == "POST" else request.url.query.decode()
            return self._query(dict(parse_qsl(encoded)))
        if path == f"{_SERVICE}/0/applyEdits":
            return self._apply_edits(json.loads(request.content))
        return httpx.Response(404)

    def _query(self, params: dict[str, str]) -> httpx.Response:
        self.queries.append(params)
        where = params.get("where", "1=1")
        if len(where) > _WHERE_LIMIT:
            return httpx.Response(400, json={"error": {"code": 400, "message": "where is too long"}})
        clauses = [f"({where})"]
        if "objectIds" in params:
            clauses.append(f"OBJECTID IN ({params['objectIds']})")
        if "geometry" in params:
            shape = json.loads(params["geometry"])
            clauses.append(f"OBJECTID BETWEEN {shape.get('xmin', shape.get('x'))} AND {shape.get('xmax', shape.get('x'))}")
        order = params.get("orderByFields", "OBJECTID")
        rows = self._table.execute(f"SELECT * FROM layer WHERE {' AND '.join(clauses)} ORDER BY {order}").fetchall()  # noqa: S608 -- in-memory test table.
        offset = int(params.get("resultOffset", 0))
        size = min(int(params.get("resultRecordCount", _PAGE_SIZE)), _PAGE_SIZE)
        page = rows[offset : offset + size]
        return httpx.Response(200, json={
            "objectIdFieldName": "OBJECTID",
            "features": [
                {"attributes": dict(zip(("OBJECTID", "kind", "state"), row, strict=True)), "geometry": {"x": row[0], "y": 0}}
                for row in page
            ],
            "exceededTransferLimit": offset + len(page) < len(rows),
        })

    def _apply_edits(self, edits: dict[str, list[dict[str, dict[str, object]]]]) -> httpx.Response:
        receipts = []
        for update in edits.get("updates", []):
            attributes = update["attributes"]
            self._table.execute(
                "UPDATE layer SET state = ? WHERE OBJECTID = ?", (attributes["state"], attributes["OBJECTID"])
            )
            receipts.append({"objectId": attributes["OBJECTID"], "success": True})
        return httpx.Response(200, json={"updateResults": receipts})

    def ids(self, where: str) -> set[int]:
        return {row[0] for row in self._table.execute(f"SELECT OBJECTID FROM layer WHERE {where}")}  # noqa: S608 -- in-memory test table.


def connect(server: LayerServer) -> None:
    honua_gp.configure(base_url="https://assets.example.com", transport=httpx.MockTransport(server))


def read_ids(layer: str, **options: object) -> list[int]:
    with honua_gp.da.SearchCursor(layer, ["OID@"], **options) as cursor:
        return [object_id for (object_id,) in cursor]


def mark_rows(layer: str, state: str) -> None:
    with honua_gp.da.UpdateCursor(layer, ["state"]) as cursor:
        for _ in cursor:
            cursor.updateRow([state])
