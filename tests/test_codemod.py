from __future__ import annotations

from pathlib import Path

from honua_sdk.codemod import main, run_codemod, transform_source

LEGACY_FIXTURE = '''\
"""Sample user module."""

# Leading comment preserved
from honua_sdk.protocols import HonuaClient, HonuaPortalClient  # keep comment
from honua_sdk.portal import HonuaPortalClient as PortalClient


def run_queries(client: HonuaClient, service_id: str, **extra: object) -> None:
    # Inline query comment
    client.query_features(
        service_id,
        0,
        out_fields=["OBJECTID"],  # field list
        return_geometry=True,
        out_sr=4326,
    )
    client.query_features(
        service_id,
        0,
        outFields="*",
        returnGeometry=False,
        outSr=3857,
    )
    # String literals and unrelated names stay untouched
    note = "out_fields return_geometry export_web_map HonuaPortalClient"
    _ = (note, PortalClient)
    client.export_web_map(service_id)
    client.exportWebMap(service_id)
    client.query_features(service_id, 0, **extra)
'''

EXPECTED_FIXTURE = '''\
"""Sample user module."""

# Leading comment preserved
from honua_sdk.protocols import HonuaClient
from honua_sdk.compat import HonuaPortalClient  # keep comment
from honua_sdk.compat import HonuaPortalClient as PortalClient


def run_queries(client: HonuaClient, service_id: str, **extra: object) -> None:
    # Inline query comment
    client.query_features(
        service_id,
        0,
        fields=["OBJECTID"],  # field list
        include_geometry=True,
        crs=4326,
    )
    client.query_features(
        service_id,
        0,
        fields="*",
        includeGeometry=False,
        crs=3857,
    )
    # String literals and unrelated names stay untouched
    note = "out_fields return_geometry export_web_map HonuaPortalClient"
    _ = (note, PortalClient)
    client.export_map(service_id)
    client.exportMap(service_id)
    client.query_features(service_id, 0, **extra)
'''


def test_transform_fixture_preserves_comments_and_strings() -> None:
    result = transform_source(LEGACY_FIXTURE, path="sample.py")

    assert result.changed is True
    assert result.updated == EXPECTED_FIXTURE
    assert result.changes == 10
    assert [diag.code for diag in result.diagnostics] == ["DYNAMIC_KWARGS"]
    assert "sample.py:" in result.diagnostics[0].format()


def test_transform_is_idempotent() -> None:
    first = transform_source(LEGACY_FIXTURE, path="sample.py")
    second = transform_source(first.updated, path="sample.py")

    assert second.changed is False
    assert second.updated == first.updated
    assert second.changes == 0
    assert second.unified_diff() == ""


def test_import_from_top_level_and_indented_scope() -> None:
    source = (
        "from honua_sdk import HonuaPortalClient\n"
        "def make():\n"
        "    from honua_sdk.portal import HonuaPortalClient, PortalItem\n"
        "    return HonuaPortalClient, PortalItem\n"
    )
    expected = (
        "from honua_sdk.compat import HonuaPortalClient\n"
        "def make():\n"
        "    from honua_sdk.portal import PortalItem\n"
        "    from honua_sdk.compat import HonuaPortalClient\n"
        "    return HonuaPortalClient, PortalItem\n"
    )
    result = transform_source(source, path="imports.py")
    assert result.updated == expected


def test_keyword_collision_emits_diagnostic_and_skips_rename() -> None:
    source = 'client.query_features("svc", 0, out_fields=["a"], fields=["b"])\n'
    result = transform_source(source, path="collision.py")

    assert result.changed is False
    assert result.updated == source
    assert len(result.diagnostics) == 1
    assert result.diagnostics[0].code == "KW_COLLISION"


def test_syntax_error_is_reported_without_crashing() -> None:
    source = "def broken(:\n"
    result = transform_source(source, path="broken.py")

    assert result.changed is False
    assert result.updated == source
    assert len(result.diagnostics) == 1
    assert result.diagnostics[0].code == "SYNTAX_ERROR"


def test_run_codemod_skips_cache_dirs_and_writes_in_place(tmp_path: Path) -> None:
    target = tmp_path / "pkg"
    target.mkdir()
    mod = target / "app.py"
    mod.write_text("client.export_web_map('svc')\n", encoding="utf-8")
    skipped = target / "__pycache__"
    skipped.mkdir()
    (skipped / "ignored.py").write_text("client.export_web_map('svc')\n", encoding="utf-8")

    dry = run_codemod(target, write=False)
    assert [item.path for item in dry] == [mod]
    assert mod.read_text(encoding="utf-8") == "client.export_web_map('svc')\n"

    applied = run_codemod(target, write=True)
    assert len(applied) == 1
    assert applied[0].changed is True
    assert mod.read_text(encoding="utf-8") == "client.export_map('svc')\n"


def test_cli_dry_run_check_write_and_missing_path(tmp_path: Path, capsys) -> None:
    missing = tmp_path / "does-not-exist"
    assert main([str(missing)]) == 2
    assert "does not exist" in capsys.readouterr().err

    target = tmp_path / "sample.py"
    target.write_text(
        "from honua_sdk.portal import HonuaPortalClient\nclient.query_features(out_sr=4326)\n",
        encoding="utf-8",
    )

    assert main([str(target), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "-from honua_sdk.portal import HonuaPortalClient" in out
    assert "+from honua_sdk.compat import HonuaPortalClient" in out
    assert "would update 1 file(s)" in out
    assert "out_sr=4326" in target.read_text(encoding="utf-8")

    assert main([str(target), "--check"]) == 1
    capsys.readouterr()

    assert main([str(target), "--write"]) == 0
    assert "updated 1 file(s)" in capsys.readouterr().out
    assert "crs=4326" in target.read_text(encoding="utf-8")

    assert main([str(target), "--check"]) == 0
    assert "would update 0 file(s)" in capsys.readouterr().out
