"""Regression tests for Wave 3 structural craft improvements."""

from __future__ import annotations

import ast
import importlib.util
import sys
from pathlib import Path

from honua_admin import _models as admin_models
from honua_sdk._source_columnar import _split_explore_kwargs
from honua_sdk.protocols import scenes as sdk_scenes

ROOT = Path(__file__).resolve().parents[1]


def test_admin_models_package_preserves_public_module_metadata() -> None:
    assert admin_models.AdminServiceSummary.__module__ == "honua_admin._models"
    assert admin_models.MigrationSourceInventoryArtifact.__module__ == "honua_admin._models"
    assert admin_models.ToolboxTranslationReport.__module__ == "honua_admin._models"
    assert admin_models.evaluate_admin_compatibility.__module__ == "honua_admin._models"


def test_scenes_reexports_preserve_public_module_metadata() -> None:
    assert sdk_scenes.HonuaSceneSummary.__module__ == "honua_sdk.protocols.scenes"
    assert sdk_scenes.HonuaScenePackageManifest.__module__ == "honua_sdk.protocols.scenes"
    assert sdk_scenes.ElevationValue.__module__ == "honua_sdk.protocols.scenes"
    assert sdk_scenes.parse_scene_package_manifest.__module__ == "honua_sdk.protocols.scenes"
    assert sdk_scenes.validate_scene_package_manifest.__module__ == "honua_sdk.protocols.scenes"
    assert sdk_scenes.enumerate_tileset_contents.__module__ == "honua_sdk.protocols.scenes"


def test_source_module_eliminates_locals_harvesting() -> None:
    source_path = ROOT / "packages/honua-sdk/honua_sdk/source.py"
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    locals_calls = [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "locals"
    ]
    assert locals_calls == []


def test_generated_client_docstrings_have_no_async_leaks() -> None:
    client_text = (ROOT / "packages/honua-sdk/honua_sdk/client.py").read_text(encoding="utf-8")
    assert "async_connect" not in client_text
    assert "An :class:`Source`" not in client_text
    assert "An :class:`HonuaClient`" not in client_text
    assert "A :class:`Source`" in client_text
    assert ":func:`connect`" in client_text


def test_split_explore_kwargs_preserves_canonical_query_options() -> None:
    query_kw, renderer, viz_kw = _split_explore_kwargs(
        {"where": "population > 10000", "fields": ["name"], "crs": 4326, "renderer": "lonboard", "color": "blue"}
    )
    assert query_kw == {"where": "population > 10000", "fields": ["name"], "crs": 4326}
    assert renderer == "lonboard"
    assert viz_kw == {"color": "blue"}


def test_gen_sync_covers_all_wave3_twin_pairs() -> None:
    module_name = "_honua_w3_gen_sync_test"
    spec = importlib.util.spec_from_file_location(module_name, ROOT / "scripts/gen_sync.py")
    assert spec is not None and spec.loader is not None
    gen_sync = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = gen_sync
    try:
        spec.loader.exec_module(gen_sync)
        covered = {twin.source_rel for twin in gen_sync.TWIN_TARGETS}
        expected = {
            "packages/honua-sdk/honua_sdk/grpc/_client.py",
            "packages/honua-sdk/honua_sdk/cursors.py",
            "packages/honua-sdk/honua_sdk/_arrow_pager.py",
            "packages/honua-sdk/honua_sdk/_auth_core.py",
            "packages/honua-sdk/honua_sdk/auth.py",
            "packages/honua-admin/honua_admin/_job_diagnostics.py",
        }
        assert expected <= covered
        assert gen_sync.check_twins() == []
    finally:
        sys.modules.pop(module_name, None)
