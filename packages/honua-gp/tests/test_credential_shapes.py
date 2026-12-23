"""The shared credential shapes, passed through the audit log, the errors and the log lines."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

from honua_gp import ExecuteError, _dispatch
from honua_gp._audit import AuditWriter, record_call
from honua_sdk._redaction import REDACTED

_REPOSITORY = Path(__file__).resolve().parents[3]
_SECRET = "s3cr3t-Value9"
_CREDENTIAL_SHAPES = {
    shape: (row["text"], row["masked"])
    for shape, row in json.loads((_REPOSITORY / "tests/fixtures/credential-shapes.json").read_text("utf-8")).items()
}


@pytest.mark.parametrize("shape", _CREDENTIAL_SHAPES)
def test_audit_log_masks_every_credential_shape(tmp_path: Path, shape: str) -> None:
    text, masked = _CREDENTIAL_SHAPES[shape]
    writer = AuditWriter(tmp_path)
    with record_call("analysis.Buffer", args=[text], kwargs={"where": text}, writer=writer):
        pass
    writer.close()
    record = json.loads(next(tmp_path.glob("audit-*.jsonl")).read_text(encoding="utf-8"))
    assert (record["args"], record["kwargs"]) == ([masked], {"where": masked})


@pytest.mark.parametrize("shape", _CREDENTIAL_SHAPES)
def test_execute_error_masks_every_credential_shape(shape: str) -> None:
    text, masked = _CREDENTIAL_SHAPES[shape]
    assert str(ExecuteError(text)) == masked


def test_geoprocessing_log_masks_credentials(caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    class _Session:
        def audit_writer(self) -> None:
            return None

        def admin_client(self) -> None:
            raise RuntimeError(f"refused token={_SECRET}")

    monkeypatch.setattr(_dispatch, "get_session", _Session)
    monkeypatch.setattr(_dispatch, "bind_arguments", lambda *_args, **_kwargs: {})
    entry = SimpleNamespace(backend="admin")
    monkeypatch.setattr(_dispatch, "_entry_or_raise", lambda _name: entry)
    monkeypatch.setattr(_dispatch, "anchor_for", lambda _name: None)
    with caplog.at_level(logging.WARNING), pytest.raises(ExecuteError) as raised:
        _dispatch.dispatch_admin("management.AddField", lambda *_args: None)
    assert _SECRET not in caplog.text + str(raised.value)
    assert REDACTED in caplog.text
