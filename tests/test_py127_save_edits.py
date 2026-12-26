"""Tests for diff_geodataframes and Source.save_edits (send only changed rows)."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

gpd = pytest.importorskip("geopandas")
Point = pytest.importorskip("shapely.geometry").Point

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk._geodataframe_diff import _values_equal, diff_geodataframes


def _frame(rows: list[dict[str, Any]], *, id_field: str = "OBJECTID") -> gpd.GeoDataFrame:
    gdf = gpd.GeoDataFrame(rows, crs="EPSG:4326")
    gdf.attrs["honua_sdk_object_id_field"] = id_field
    return gdf


def _parse_apply_edits_body(request: httpx.Request) -> dict[str, Any]:
    raw = request.content.decode("utf-8")
    if "application/json" in request.headers.get("content-type", ""):
        return dict(json.loads(raw))
    parsed = parse_qs(raw)
    return {key: values[0] for key, values in parsed.items()}


def _apply_edits_response(body: dict[str, Any]) -> httpx.Response:
    payload: dict[str, Any] = {}
    if "adds" in body:
        adds = json.loads(body["adds"]) if isinstance(body["adds"], str) else body["adds"]
        payload["addResults"] = [{"objectId": 2000 + i, "success": True} for i in range(len(adds))]
    if "updates" in body:
        updates = json.loads(body["updates"]) if isinstance(body["updates"], str) else body["updates"]
        payload["updateResults"] = [
            {"objectId": feat["attributes"]["OBJECTID"], "success": True} for feat in updates
        ]
    if "deletes" in body:
        raw_deletes = body["deletes"]
        deletes = [int(item) for item in raw_deletes.split(",") if item] if isinstance(raw_deletes, str) else raw_deletes
        payload["deleteResults"] = [{"objectId": oid, "success": True} for oid in deletes]
    return httpx.Response(200, json=payload)


def test_changing_three_of_thousand_rows_sends_only_three_updates() -> None:
    rows = [
        {"OBJECTID": idx, "name": f"row-{idx}", "score": float("nan") if idx % 10 == 0 else float(idx), "geometry": Point(idx, 0)}
        for idx in range(1, 1001)
    ]
    original = _frame(rows)
    edited = original.copy(deep=True)
    edited.loc[edited["OBJECTID"].isin([5, 500, 999]), "name"] = "changed"

    sent: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = _parse_apply_edits_body(request)
        sent.append(body)
        return _apply_edits_response(body)

    with HonuaClient("https://gis.example.test", transport=httpx.MockTransport(handler)) as client:
        results = client.layer("parcels", 0).save_edits(original, edited)

    assert len(results) == 1
    assert len(sent) == 1
    assert "adds" not in sent[0]
    assert "deletes" not in sent[0]
    updates = sent[0]["updates"]
    assert [feat["attributes"]["OBJECTID"] for feat in updates] == [5, 500, 999]
    assert all(feat["attributes"]["name"] == "changed" for feat in updates)


def test_noop_save_sends_zero_requests() -> None:
    original = _frame([{"OBJECTID": 1, "name": "a", "geometry": Point(1, 2)}])
    edited = original.copy(deep=True)

    def handler(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("No request should be sent for an unchanged frame")

    with HonuaClient("https://gis.example.test", transport=httpx.MockTransport(handler)) as client:
        assert client.layer("parcels", 0).save_edits(original, edited) == ()


def test_diff_handles_adds_updates_deletes_and_batching() -> None:
    original = _frame(
        [
            {"OBJECTID": 1, "name": "a", "geometry": Point(1, 1)},
            {"OBJECTID": 2, "name": "b", "geometry": Point(2, 2)},
            {"OBJECTID": 3, "name": "c", "geometry": Point(3, 3)},
            {"OBJECTID": 4, "name": "d", "geometry": Point(4, 4)},
        ]
    )
    edited = _frame(
        [
            {"OBJECTID": 1, "name": "a-edit", "geometry": Point(1, 1)},
            {"OBJECTID": 2, "name": "b", "geometry": Point(2, 9)},
            {"OBJECTID": 3, "name": "c-edit", "geometry": Point(3, 3)},
            {"OBJECTID": None, "name": "new-row", "geometry": Point(5, 5)},
        ]
    )
    changes = diff_geodataframes(original, edited, id_field="OBJECTID")
    assert len(changes.adds) == 1
    assert len(changes.updates) == 3
    assert changes.deletes == (4,)

    sent: list[tuple[dict[str, Any], str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = _parse_apply_edits_body(request)
        sent.append((body, request.headers.get("Idempotency-Key")))
        return _apply_edits_response(body)

    with HonuaClient("https://gis.example.test", transport=httpx.MockTransport(handler)) as client:
        results = client.layer("parcels", 0).save_edits(original, edited, batch_size=2, idempotency_key="save-1")

    assert len(results) == 4  # 1 add + 2 update batches + 1 delete
    assert [key for _, key in sent] == ["save-1:0", "save-1:1", "save-1:2", "save-1:3"]


@pytest.mark.anyio
async def test_async_save_edits_and_validation() -> None:
    original = _frame(
        [
            {"OBJECTID": 10, "name": "x", "geometry": Point(0, 0)},
            {"OBJECTID": 11, "name": "y", "geometry": Point(1, 1)},
        ]
    )
    edited = original.copy(deep=True)
    edited.loc[edited["OBJECTID"] == 10, "name"] = "x2"

    def handler(request: httpx.Request) -> httpx.Response:
        return _apply_edits_response(_parse_apply_edits_body(request))

    async with AsyncHonuaClient("https://gis.example.test", transport=httpx.MockTransport(handler)) as client:
        results = await client.layer("parcels", 0).save_edits(original, edited, id_field="OBJECTID")
        with pytest.raises(ValueError, match="positive integer"):
            await client.layer("parcels", 0).save_edits(original, edited, id_field="OBJECTID", batch_size=0)

    assert len(results) == 1
    assert results[0].update_results[0].object_id == 10


def test_diff_rejects_fractional_ids_distinguishes_containers_and_bools_and_validates_kwargs() -> None:
    assert not _values_equal([None], None)
    assert not _values_equal(0, False)
    assert not _values_equal(1, True)
    assert _values_equal(float("nan"), float("nan"))

    original = _frame([{"OBJECTID": 1, "name": "a", "geometry": Point(0, 0)}])
    bad_id = _frame([{"OBJECTID": 1.5, "name": "a", "geometry": Point(0, 0)}])
    with pytest.raises(ValueError, match="must hold integers"):
        diff_geodataframes(original, bad_id, id_field="OBJECTID")

    def handler(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("No request should be sent")

    with HonuaClient("https://gis.example.test", transport=httpx.MockTransport(handler)) as client:
        layer = client.layer("parcels", 0)
        with pytest.raises(TypeError, match="unexpected keyword argument 'batchSize'"):
            layer.save_edits(original, original, batchSize=10)
        with pytest.raises(ValueError, match="positive integer"):
            layer.save_edits(original, original, batch_size=0)
