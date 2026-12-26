"""Regression checks that consolidated coercion helpers live once in models._helpers."""

from __future__ import annotations

import ast
from pathlib import Path

from honua_sdk.models._helpers import (
    _first_not_none,
    _first_present,
    _non_empty_str,
    _non_empty_str_tuple,
    _str_tuple,
    _strict_int,
)

_SDK_ROOT = Path(__file__).resolve().parents[1] / "packages/honua-sdk/honua_sdk"
_DEDUPED_MODULES = (
    "_portal_models.py",
    "protocols/_typed_responses.py",
    "realtime/_events.py",
    "realtime/_models.py",
    "gp_diagnostics/_coerce.py",
    "_auth_core.py",
    "_query.py",
)
_BANNED_LOCAL_DEFS = {"_opt_str", "_opt_int", "_str_tuple", "_first_present", "_optional_int", "_optional_cursor"}


def test_shared_helper_semantics() -> None:
    assert _non_empty_str("abc") == "abc"
    assert _non_empty_str("") is None
    assert _non_empty_str(123) is None

    assert _strict_int(7) == 7
    assert _strict_int(True) is None
    assert _strict_int(7.0) is None
    assert _strict_int("7") is None

    assert _first_present({"a": None, "b": 2}, "a", "b") is None
    assert _first_not_none({"a": None, "b": 2}, "a", "b") == 2
    assert _first_not_none({}, "a", "b") is None

    assert _str_tuple(["a", "", 1, "b"]) == ("a", "", "b")
    assert _str_tuple("abc") == ()
    assert _str_tuple(b"abc") == ()
    assert _non_empty_str_tuple(["a", "", 1, "b"]) == ("a", "b")


def test_deduped_modules_do_not_redefine_shared_helpers() -> None:
    offenders: list[str] = []
    for rel in _DEDUPED_MODULES:
        tree = ast.parse((_SDK_ROOT / rel).read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name in _BANNED_LOCAL_DEFS:
                offenders.append(f"{rel}:{node.name}")
    assert not offenders, f"Duplicate local helper definition(s): {offenders}"
