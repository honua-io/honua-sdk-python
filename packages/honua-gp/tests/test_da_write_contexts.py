"""Isolation of buffered geoprocessing writes across cursor contexts."""

from __future__ import annotations

from typing import Any

import pytest

import honua_gp


class _RecordingSource:
    def __init__(self) -> None:
        self.edits: list[dict[str, Any]] = []

    def iter_features(self, **_: Any) -> Any:
        return iter([{"attributes": {"OBJECTID": 1, "name": "original"}}])

    def apply_edits(self, **kwargs: Any) -> Any:
        self.edits.append(kwargs)
        if len(self.edits) == 1:
            raise RuntimeError("Unknown outcome")
        key = "adds" if "adds" in kwargs else "updates"
        return {f"{key[:-1]}Results": [{"success": True}]}


@pytest.mark.parametrize("operation", ["adds", "updates"])
def test_aborted_or_failed_context_never_replays_edits(monkeypatch: pytest.MonkeyPatch, operation: str) -> None:
    source = _RecordingSource()
    monkeypatch.setattr(honua_gp.da, "_client_source", lambda _: (source, None))
    create = honua_gp.da.InsertCursor if operation == "adds" else honua_gp.da.UpdateCursor
    cursor = create("roads", ["name"])

    def queue(name: str) -> None:
        if operation == "adds":
            assert cursor.insertRow([name]) == 1
        else:
            assert next(cursor) == ["original"]
            cursor.updateRow([name])
            if name == "aborted":
                cursor.deleteRow()

    with pytest.raises(ValueError, match="abort"):
        with cursor:
            queue("aborted")
            raise ValueError("abort")
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="context manager"):
        cursor.flush()
    assert source.edits == []

    with pytest.raises(honua_gp.ExecuteError, match="Unknown outcome"):
        with cursor:
            queue("failed")
    with pytest.raises(honua_gp.HonuaGpConfigurationError):
        cursor.flush()

    with cursor:
        queue("new")
        cursor.close()
    assert [[item["attributes"]["name"] for item in batch[operation]] for batch in source.edits] == [["failed"], ["new"]]
    assert all("deletes" not in batch for batch in source.edits)
