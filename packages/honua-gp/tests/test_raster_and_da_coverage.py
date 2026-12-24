"""Targeted unit coverage for honua_gp._raster_tools and honua_gp.da."""

from __future__ import annotations

import base64
from types import SimpleNamespace
from typing import Any

import pytest

import honua_gp
from _promoted_fakes import NamedLayersClient
from honua_gp import _layer_reads, _raster_tools, da
from honua_gp.da import _columns
from honua_gp._errors import (
    ExecuteError,
    HonuaGpConfigurationError,
    HonuaGpUnsupportedError,
)
from honua_gp._process_jobs import JobOutcome
from honua_sdk.errors import HonuaError
from honua_sdk.geoprocessing import LayerReference, StorageLayerId


def test_raster_tools_inputs_and_result_handle(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(HonuaGpConfigurationError, match="inline-GeoJSON"):
        _raster_tools.encode_feature_collection(LayerReference.from_catalog_layer(StorageLayerId(0)))
    with pytest.raises(HonuaGpConfigurationError, match="Expected a GeoJSON FeatureCollection"):
        _raster_tools.encode_feature_collection("not-a-fc")

    bag: dict[str, Any] = {}
    _raster_tools.merge_parameters(bag, {"keep": True, "flag": False, "drop": None, "text": "ok"})
    assert bag == {"keep": "true", "flag": "false", "text": "ok"}

    calls: list[tuple[str, Any]] = []

    class _FakeGp:
        def __init__(self, _client: Any) -> None:
            pass

        def consume_result(self, results: Any) -> Any:
            calls.append(("consume", results))
            return {"consumed": True}

        def result_to_xarray(self, results: Any) -> Any:
            calls.append(("xarray", results))
            return "xr-arr"

        def _result_geodataframe(self, results: Any) -> Any:
            calls.append(("gdf", results))
            return "gdf-obj"

        def result_raster_bytes(self, results: Any) -> bytes:
            calls.append(("bytes", results))
            return b"II*\x00"

    honua_gp.configure(base_url="https://example.test", api_key="k", client=object())
    monkeypatch.setattr("honua_sdk.geoprocessing.HonuaGeoprocessing", _FakeGp)

    handle = _raster_tools.RasterResult(results={"kind": "Raster"}, job_id="j1", process_id="surface.slope", kind="Raster")
    assert handle.consume() == {"consumed": True}
    assert handle.to_xarray() == "xr-arr"
    assert handle.to_geodataframe() == "gdf-obj"
    assert handle.raster_bytes == b"II*\x00"
    assert [c[0] for c in calls] == ["consume", "xarray", "gdf", "bytes"]


def test_raster_tools_dispatch_and_json_consumption(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(HonuaGpConfigurationError, match="not a raster-backed"):
        _raster_tools.run_raster_process("analysis.Buffer", {})

    honua_gp.configure(base_url="https://example.test", api_key="k", client=object(), processes_client=object())
    monkeypatch.setattr(
        _raster_tools,
        "submit_and_wait",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("network down")),
    )
    with pytest.raises(ExecuteError, match="network down"):
        _raster_tools.run_raster_process("sa.Slope", {"layerId": "r1"})

    outcome = JobOutcome(
        job_id="j2",
        status="successful",
        status_info={"jobID": "j2", "status": "successful"},
        results={"kind": "Table", "value": "bad"},
    )
    monkeypatch.setattr(_raster_tools, "_consume_json", lambda _r: (_ for _ in ()).throw(ValueError("bad json")))
    with pytest.raises(ExecuteError, match="failed to read its Table output"):
        _raster_tools._consume("sa.ZonalStatisticsAsTable", "raster.zonal-statistics", {}, "Table", outcome, "#a")
    monkeypatch.setattr(_raster_tools, "_consume_json", lambda _r: (_ for _ in ()).throw(ExecuteError("exec-boom")))
    with pytest.raises(ExecuteError, match="exec-boom"):
        _raster_tools._consume("sa.ZonalStatisticsAsTable", "raster.zonal-statistics", {}, "Table", outcome, "#a")

    assert _raster_tools._member_for_json({"kind": "Scalar", "value": {"a": 1}}) == {"kind": "Scalar", "value": {"a": 1}}
    assert _raster_tools._member_for_json({"other": 1}) is None
    assert _raster_tools._decode_inline_json({"value": [1, 2]}) == (True, [1, 2])
    b64 = base64.b64encode(b'{"x":1}').decode("ascii")
    assert _raster_tools._decode_inline_json({"href": f"data:application/json;base64,{b64}"}) == (True, {"x": 1})
    assert _raster_tools._decode_inline_json({"href": "data:application/json,%7B%22y%22%3A2%7D"}) == (True, {"y": 2})
    assert _raster_tools._decode_inline_json({"value": "plain-text"}) == (False, None)
    assert _raster_tools._data_uri_bytes("https://example.test/out.json") is None


def test_raster_tools_consume_json_href_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeGp:
        def __init__(self, _client: Any) -> None:
            pass

        def consume_result(self, results: Any) -> Any:
            return {"fetched": results["out"]["href"]}

    honua_gp.configure(base_url="https://example.test", api_key="k", client=object())
    monkeypatch.setattr("honua_sdk.geoprocessing.HonuaGeoprocessing", _FakeGp)
    res = _raster_tools._consume_json({"out": {"kind": "Table", "href": "https://example.test/table.json"}})
    assert res == {"fetched": "https://example.test/table.json"}


def test_da_helpers_oid_edits_shape_payload_and_sql() -> None:
    honua_gp.configure(base_url="https://example.test", api_key="k", client=object())
    with pytest.raises(HonuaGpConfigurationError, match="Source facade"):
        da._client_source("layers/0")

    assert _layer_reads._extract_oid_from_mapping({"objectIdField": "fid"}) == "fid"
    assert _layer_reads._extract_oid_from_mapping({}) is None
    assert _layer_reads.object_id_field({"fields": "not-a-seq"}) == "OBJECTID"
    assert _layer_reads.object_id_field({"fields": [{"type": "oid", "name": "gid"}]}) == "gid"
    assert _layer_reads.object_id_field({"fields": [SimpleNamespace(type="string", name="n")]}) == "OBJECTID"

    class _ErrSchema:
        def schema(self) -> Any:
            raise HonuaError("boom")

    assert _layer_reads.resolve_oid_field(_ErrSchema()) == "OBJECTID"
    assert _layer_reads.resolve_oid_field(SimpleNamespace(schema=lambda: SimpleNamespace(raw={"objectIdFieldName": "pk"}))) == "pk"
    assert _layer_reads.resolve_oid_field(SimpleNamespace(schema=lambda: {"fields": [{"type": "esriFieldTypeOID", "name": "id2"}]})) == "id2"

    many_fails = {
        "addResults": [
            "skip-non-mapping",
            {"success": False, "error": "plain-err"},
            {"success": False, "error": {"code": 500, "message": "m1"}},
            {"success": False, "error": {"description": "m2"}},
            {"success": False, "error": {"code": 501}},
            {"success": False, "error": {"code": 502}},
            {"success": False, "error": {"code": 503}},
        ]
    }
    with pytest.raises(ExecuteError, match="6 total failures"):
        da._check_apply_edits_result(many_fails, {"addResults": [None] * 6}, qualified_name="da.InsertCursor")

    with pytest.raises(ExecuteError, match="one or more failed edit"):
        da._check_apply_edits_result(
            SimpleNamespace(to_dict=lambda: {}, all_succeeded=False), {}, qualified_name="da.UpdateCursor"
        )

    assert _layer_reads._oid_from_attrs({"name": "a"}) is None
    assert _layer_reads.attrs_for_feature(12345) == {}

    assert _columns._shape_value({"bad": object()}, "SHAPE@JSON") is None
    assert _columns._shape_value({"x": 1, "y": 2}, "SHAPE@") == {"x": 1, "y": 2}
    assert _columns._shape_value({"unknown": True}, "SHAPE@X") is None

    assert da._payload_for_row(['{"x":1,"y":2}'], ["SHAPE@JSON"])["geometry"] == {"x": 1, "y": 2}
    with pytest.raises(HonuaGpConfigurationError, match="valid JSON"):
        da._payload_for_row(["{not-json"], ["SHAPE@JSON"])
    assert da._payload_for_row([{"x": 3, "y": 4}], ["SHAPE@"])["geometry"] == {"x": 3, "y": 4}
    assert da._out_fields_for_cursor(["*", "name"]) is None

    with pytest.raises(HonuaGpUnsupportedError):
        da._order_by_from_sql_clause(("only-one",))
    assert da._order_by_from_sql_clause((None, "  ")) is None
    with pytest.raises(HonuaGpUnsupportedError):
        da._order_by_from_sql_clause((None, "GROUP BY x"))


class _SingleSourceClient(NamedLayersClient):
    def __init__(self, source: Any) -> None:
        self._source = source

    def source(self, _descriptor: Any) -> Any:
        return self._source


class _FakeCursorSource:
    def __init__(
        self,
        features: list[Any],
        *,
        fail_next: Exception | None = None,
        fail_iter: Exception | None = None,
    ) -> None:
        self._features = features
        self._fail_next = fail_next
        self._fail_iter = fail_iter

    def iter_features(self, **_kw: Any) -> Any:
        if self._fail_iter is not None:
            raise self._fail_iter

        def _gen() -> Any:
            yield from self._features
            if self._fail_next is not None:
                raise self._fail_next

        return _gen()


def test_da_search_and_update_cursor_errors() -> None:
    def _use(src: Any) -> None:
        honua_gp.configure(base_url="https://example.test", api_key="k", client=_SingleSourceClient(src))

    _use(_FakeCursorSource([{"attributes": {"OBJECTID": 1, "name": "a"}}]))
    cur = da.SearchCursor("layers/0", "name")
    cur.__enter__()
    assert next(cur) == ("a",)
    cur.reset()
    assert list(cur) == [("a",)]
    cur.close()

    for err in (RuntimeError("stream broke"), ExecuteError("already-exec")):
        _use(_FakeCursorSource([], fail_next=err))
        with da.SearchCursor("layers/0", ["name"]) as c, pytest.raises(ExecuteError):
            list(c)

    _use(_FakeCursorSource([{"attributes": {"name": "no-oid"}}]))
    with da.UpdateCursor("layers/0", ["name"]) as uc:
        with pytest.raises(HonuaGpConfigurationError, match="before the cursor produced"):
            uc.updateRow(["x"])
        with pytest.raises(HonuaGpConfigurationError, match="before the cursor produced"):
            uc.deleteRow()
        next(uc)
        with pytest.raises(HonuaGpConfigurationError, match="OID-bearing"):
            uc.updateRow(["x"])
        with pytest.raises(HonuaGpConfigurationError, match="OID-bearing"):
            uc.deleteRow()
        uc.reset()

    for err in (RuntimeError("iter-boom"), ExecuteError("iter-exec")):
        _use(_FakeCursorSource([], fail_iter=err))
        with da.UpdateCursor("layers/0", ["name"]) as uc, pytest.raises(ExecuteError):
            next(uc)
    for err in (RuntimeError("next-boom"), ExecuteError("next-exec")):
        _use(_FakeCursorSource([], fail_next=err))
        with da.UpdateCursor("layers/0", ["name"]) as uc, pytest.raises(ExecuteError):
            next(uc)


def test_da_flush_errors_and_stubs() -> None:
    class _EditSource:
        def __init__(self, *, fail_edits: Exception | None = None, has_edits: bool = True) -> None:
            self._fail_edits = fail_edits
            if has_edits:
                self.apply_edits = self._apply_edits  # type: ignore[method-assign]

        def iter_features(self, **_kw: Any) -> Any:
            return iter([{"attributes": {"OBJECTID": 1, "name": "a"}}])

        def _apply_edits(self, **_kw: Any) -> dict[str, Any]:
            if self._fail_edits is not None:
                raise self._fail_edits
            return {f"{key[:-1]}Results": [{"success": True} for _ in batch] for key, batch in _kw.items()}

    def _use(src: Any) -> None:
        honua_gp.configure(base_url="https://example.test", api_key="k", client=_SingleSourceClient(src))

    _use(_EditSource(has_edits=False))
    with pytest.raises(HonuaGpConfigurationError, match="apply_edits"):
        with da.UpdateCursor("layers/0", ["OID@", "name"]) as uc:
            next(uc)
            uc.updateRow([1, "b"])
    with pytest.raises(HonuaGpConfigurationError, match="apply_edits"):
        with da.InsertCursor("layers/0", ["name"]) as ic:
            ic.insertRow(["b"])

    _use(_EditSource(fail_edits=ExecuteError("edit-exec")))
    with pytest.raises(ExecuteError, match="edit-exec"):
        with da.UpdateCursor("layers/0", ["OID@", "name"]) as uc:
            next(uc)
            uc.updateRow([1, "b"])
    with pytest.raises(ExecuteError, match="edit-exec"):
        with da.InsertCursor("layers/0", ["name"]) as ic:
            ic.insertRow(["b"])

    _use(_EditSource())
    with pytest.raises(RuntimeError, match="abort-body"):
        with da.UpdateCursor("layers/0", ["OID@", "name"]) as uc:
            next(uc)
            uc.updateRow([1, "b"])
            raise RuntimeError("abort-body")

    for stub in (da.Editor, da.NumPyArrayToFeatureClass, da.ExtendTable):
        with pytest.raises(HonuaGpUnsupportedError):
            stub()
