"""Cross-page edits and receipt validation for GP cursors."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from honua_sdk import ApplyEditsResult, HonuaClient

from honua_gp import da
from honua_gp._errors import ExecuteError, HonuaGpConfigurationError


def _source(monkeypatch, result):
    source = SimpleNamespace(
        iter_features=lambda **_: iter([{"attributes": {"OBJECTID": n}} for n in (1, 2)]),
        apply_edits=Mock(return_value=result),
    )
    monkeypatch.setattr(da, "_client_source", lambda _: (source, None))
    return source


@pytest.mark.parametrize("exhausted", [True, False])
def test_search_cursor_reopens_with_fresh_selection(monkeypatch, exhausted):
    source = _source(monkeypatch, {})
    cursor = da.SearchCursor("roads", ["OID@"])
    with cursor:
        assert next(cursor) == (1,)
        if exhausted:
            assert list(cursor) == [(2,)]
    source.iter_features = lambda **_: iter([{"attributes": {"OBJECTID": 7}}])
    with cursor:
        assert list(cursor) == [(7,)]


_SUCCESS = {"success": True, "objectId": 1}


@pytest.mark.parametrize("result", [
    ApplyEditsResult.from_dict({"addResults": [_SUCCESS]}),
    {"addResults": [_SUCCESS]},
])
def test_flush_preserves_the_source_receipt(monkeypatch, result):
    _source(monkeypatch, result)
    with da.InsertCursor("roads", ["name"]) as cursor:
        cursor.insertRow(["a"])
        assert cursor.flush() is result


@pytest.mark.parametrize("result", [
    ApplyEditsResult.from_dict({"addResults": [_SUCCESS]}),
    {"addResults": [_SUCCESS]},
    {"addResults": [_SUCCESS] * 3},
    {"addResults": [_SUCCESS, {}]},
    {"addResults": [_SUCCESS, _SUCCESS], "deleteResults": [_SUCCESS]},
    {},
])
def test_bad_add_receipts_raise_without_replay(monkeypatch, result):
    source = _source(monkeypatch, result)
    with da.InsertCursor("roads", ["name"]) as cursor:
        cursor.insertRow(["a"])
        cursor.insertRow(["b"])
        with pytest.raises(ExecuteError, match="Reconcile"):
            cursor.flush()
        assert cursor.flush() is None
    source.apply_edits.assert_called_once()


@pytest.mark.parametrize("result", [
    {"updateResults": [_SUCCESS]},
    {"updateResults": [_SUCCESS, _SUCCESS]},
    {"updateResults": [_SUCCESS], "deleteResults": [_SUCCESS]},
    {"updateResults": [dict(_SUCCESS, objectId=2)], "deleteResults": [dict(_SUCCESS, objectId=2)]},
])
def test_mixed_receipts_must_match_operation_and_target(monkeypatch, result):
    source = _source(monkeypatch, result)
    with da.UpdateCursor("roads", ["name"]) as cursor:
        next(cursor)
        cursor.updateRow(["a"])
        next(cursor)
        cursor.deleteRow()
        with pytest.raises(ExecuteError, match="Reconcile"):
            cursor.flush()
        assert cursor.flush() is None
    source.apply_edits.assert_called_once()


@pytest.mark.parametrize(("fields", "values"), [
    (["SHAPE@XY"], [(10, 11)]),
    (["shape@y", "SHAPE@X"], [11, 10]),
])
def test_point_tokens_write_geometry(monkeypatch, fields, values):
    source = _source(monkeypatch, {"addResults": [_SUCCESS]})
    with da.InsertCursor("roads", ["name", *fields]) as cursor:
        cursor.insertRow(["point", *values])
    point = {"attributes": {"name": "point"}, "geometry": {"x": 10, "y": 11}}
    source.apply_edits.assert_called_once_with(adds=[point])
    source.apply_edits.return_value = {"updateResults": [_SUCCESS]}
    with da.UpdateCursor("roads", ["name", *fields]) as cursor:
        next(cursor)
        cursor.updateRow(["point", *values])
    point["attributes"]["OBJECTID"] = 1
    source.apply_edits.assert_called_with(updates=[point])


@pytest.mark.parametrize(("fields", "values"), [
    (["SHAPE@X"], [10]),
    (["SHAPE@Y"], [11]),
    (["SHAPE@XY"], [(1,)]),
    (["SHAPE@XY"], [(1, float("nan"))]),
    (["SHAPE@XY", "SHAPE@"], [(1, 2), None]),
    (["SHAPE@XYZ"], [(1, 2, 3)]),
])
def test_incomplete_or_unsupported_shape_tokens_fail_before_write(monkeypatch, fields, values):
    source = _source(monkeypatch, {})
    with da.InsertCursor("roads", fields) as cursor, pytest.raises(HonuaGpConfigurationError):
        cursor.insertRow(values)
    source.apply_edits.assert_not_called()


class _PagedRoads:
    def __init__(self):
        self.open_ids = [1, 2, 3, 4]
        self.batches = []

    def __call__(self, request):
        if request.url.path.endswith("/query"):
            return self._query(request.url.params)
        if request.url.path.endswith("/applyEdits"):
            edit = json.loads(request.content)
            if "deletes" in edit:
                key, oid = "deleteResults", edit["deletes"][0]
            else:
                attrs = edit["updates"][0]["attributes"]
                assert attrs["state"] == "closed"
                key, oid = "updateResults", attrs["OBJECTID"]
            self.open_ids.remove(oid)
            return httpx.Response(200, json={key: [dict(_SUCCESS, objectId=oid)]})
        return httpx.Response(200, json={"objectIdField": "OBJECTID"})

    def _query(self, params):
        assert params["where"] == "state = 'open'"
        ids = self.open_ids
        if "objectIds" in params:
            self.batches.append(params["objectIds"])
            ids = [n for n in ids if str(n) in params["objectIds"].split(",")]
        offset = int(params.get("resultOffset", 0))
        return httpx.Response(200, json={
            "objectIdFieldName": "OBJECTID",
            "features": [
                {"attributes": {"OBJECTID": n, "state": "open"}} for n in ids[offset:offset + 2]
            ],
            "exceededTransferLimit": offset + 2 < len(ids),
        })


@pytest.mark.parametrize("delete", [True, False])
def test_mid_iteration_flush_keeps_original_selection(monkeypatch, delete):
    roads = _PagedRoads()
    with HonuaClient("http://example.test", transport=httpx.MockTransport(roads)) as client:
        monkeypatch.setattr(da, "_client_source", lambda _: (client.layer("roads", 0), None))
        with da.UpdateCursor("roads", ["state"], where_clause="state = 'open'") as cursor:
            for row in cursor:
                assert row == ["open"]
                if delete:
                    cursor.deleteRow()
                else:
                    cursor.updateRow(["closed"])
                cursor.flush()
    assert roads.open_ids == []
    assert roads.batches == ["1,2,3,4"] * 2


def test_search_cursor_reads_a_layer_of_more_than_one_hundred_pages(monkeypatch):
    row_count, server_page_limit = 12_000, 80

    def serve(request):
        if not request.url.path.endswith("/query"):
            return httpx.Response(200, json={"objectIdField": "OBJECTID"})
        params = request.url.params
        start = int(params.get("resultOffset", 0))
        stop = min(start + min(int(params["resultRecordCount"]), server_page_limit), row_count)
        return httpx.Response(200, json={
            "objectIdFieldName": "OBJECTID",
            "features": [{"attributes": {"OBJECTID": n}} for n in range(start + 1, stop + 1)],
            "exceededTransferLimit": stop < row_count,
        })

    with HonuaClient("http://example.test", transport=httpx.MockTransport(serve)) as client:
        monkeypatch.setattr(da, "_client_source", lambda _: (client.layer("roads", 0), None))
        with da.SearchCursor("roads", ["OID@"]) as cursor:
            assert [row[0] for row in cursor] == list(range(1, row_count + 1))
