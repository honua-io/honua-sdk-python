"""Regression checks ensuring honua_sdk.ogc stays on the shared protocol base."""

from __future__ import annotations

import ast
from pathlib import Path

from honua_sdk.ogc import (
    AsyncHonuaOgcFeatureCollection,
    AsyncHonuaOgcFeatures,
    HonuaOgcFeatureCollection,
    HonuaOgcFeatures,
)
from honua_sdk.protocols._base import _AsyncProtocol, _SyncProtocol

_OGC_PATH = Path(__file__).resolve().parents[1] / "packages/honua-sdk/honua_sdk/ogc.py"
_REMOVED_HELPERS = {
    "_metadata_params",
    "_comma_text",
    "_items_params",
    "_item_params",
    "_collection_path",
    "_features_from_collection",
}


def test_ogc_clients_inherit_shared_protocol_base() -> None:
    assert issubclass(HonuaOgcFeatures, _SyncProtocol)
    assert issubclass(HonuaOgcFeatureCollection, _SyncProtocol)
    assert issubclass(AsyncHonuaOgcFeatures, _AsyncProtocol)
    assert issubclass(AsyncHonuaOgcFeatureCollection, _AsyncProtocol)


def test_ogc_defines_no_duplicate_base_helpers_and_stays_compact() -> None:
    text = _OGC_PATH.read_text(encoding="utf-8")
    tree = ast.parse(text)
    top_defs = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
    assert not (_REMOVED_HELPERS & top_defs)

    hand_lines = 0
    in_generated = False
    for line in text.splitlines():
        if line.startswith("# gen_sync: begin "):
            in_generated = True
        elif line.startswith("# gen_sync: end "):
            in_generated = False
        elif not in_generated:
            hand_lines += 1
    assert hand_lines < 400, f"ogc.py hand-maintained lines should be < 400, got {hand_lines}"
