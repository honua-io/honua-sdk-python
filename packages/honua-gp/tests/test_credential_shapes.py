"""The shared credential shapes, passed through the audit log, the errors and the log lines."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from honua_gp import ExecuteError
from honua_gp._audit import AuditWriter, record_call
from honua_gp._errors import wrap_execute_error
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


def test_wrap_execute_error_masks_credentials() -> None:
    with pytest.raises(ExecuteError) as raised:
        with wrap_execute_error("management.AddField"):
            raise RuntimeError(f"refused token={_SECRET}")
    assert _SECRET not in str(raised.value)
    assert REDACTED in str(raised.value)
