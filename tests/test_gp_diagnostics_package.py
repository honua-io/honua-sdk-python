"""Structure and public-API stability contracts for the ``gp_diagnostics`` package."""

from __future__ import annotations

from pathlib import Path

from honua_sdk import gp_diagnostics

_PACKAGE_DIR = Path(gp_diagnostics.__file__).resolve().parent
_MAX_MODULE_LINES = 400


def test_gp_diagnostics_is_split_under_line_budget() -> None:
    modules = sorted(_PACKAGE_DIR.glob("*.py"))
    assert len(modules) >= 5
    for path in modules:
        line_count = len(path.read_text(encoding="utf-8").splitlines())
        assert line_count <= _MAX_MODULE_LINES, f"{path.name} has {line_count} lines (> {_MAX_MODULE_LINES})"


def test_gp_diagnostics_uses_shared_redaction_module() -> None:
    cli_src = (_PACKAGE_DIR / "_cli.py").read_text(encoding="utf-8")
    local_src = (_PACKAGE_DIR / "_local.py").read_text(encoding="utf-8")
    journal_src = (_PACKAGE_DIR / "_local_journal.py").read_text(encoding="utf-8")
    assert "from honua_sdk._redaction import" in cli_src
    assert "from honua_sdk._redaction import" in local_src
    assert "from honua_sdk._redaction import" in journal_src


def test_gp_diagnostics_public_symbols_pin_module_identity() -> None:
    for name in gp_diagnostics.__all__:
        obj = getattr(gp_diagnostics, name)
        if name in {"ClientFactory", "JsonObject"} or name.isupper():
            continue
        assert getattr(obj, "__module__", None) == "honua_sdk.gp_diagnostics", (
            f"{name}.__module__ is {getattr(obj, '__module__', None)!r}"
        )
