"""``llms.txt`` states the public API and the documentation as they are now."""

from __future__ import annotations

import copy
import json
import re
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from scripts import gen_llms
from scripts.compatibility_gate import API_SNAPSHOT_PATH

_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A copy of the files that the generator reads and writes."""
    for name in ("llms.txt", "scripts/llms_header.md"):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        shutil.copyfile(_ROOT / name, tmp_path / name)
    shutil.copytree(_ROOT / "docs", tmp_path / "docs", ignore=shutil.ignore_patterns("llms.txt"))
    monkeypatch.setattr(gen_llms, "OUTPUT_PATH", tmp_path / "llms.txt")
    monkeypatch.setattr(gen_llms, "HEADER_PATH", tmp_path / "scripts/llms_header.md")
    monkeypatch.setattr(gen_llms, "SUMMARY_PATH", tmp_path / "docs/SUMMARY.md")
    monkeypatch.setattr(gen_llms, "ROOT", tmp_path)
    yield tmp_path


@pytest.fixture
def surface(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The public API that the generator sees, free to change."""
    changed: dict[str, Any] = copy.deepcopy(json.loads(API_SNAPSHOT_PATH.read_text(encoding="utf-8")))
    monkeypatch.setattr(gen_llms, "collect_public_api_surface", lambda: changed)
    return changed


def _check() -> int:
    return gen_llms.main(["--check"])


def test_the_committed_file_is_current_and_short() -> None:
    assert _check() == 0
    assert len((_ROOT / "llms.txt").read_text(encoding="utf-8").splitlines()) < 200


def test_every_public_method_is_listed(surface: dict[str, Any]) -> None:
    text = (_ROOT / "llms.txt").read_text(encoding="utf-8")
    listed = set(re.findall(r"\w+", text[text.index("## Public API") :]))
    for contents in surface["modules"].values():
        for symbol in contents["symbols"].values():
            assert set(symbol.get("methods", ())) <= listed


@pytest.mark.parametrize(
    "renamed",
    [
        ("honua_sdk", "Source", "query"),
        ("honua_sdk", "HonuaClient", "close"),
        ("honua_sdk", "AsyncHonuaClient", "close"),
        ("honua_sdk.agent_tools", "ToolSpec", "to_openai"),
        ("honua_admin", "HonuaAdminClient", "list_folders"),
    ],
)
def test_a_renamed_public_method_makes_the_file_stale(
    checkout: Path, surface: dict[str, Any], renamed: tuple[str, str, str]
) -> None:
    module, owner, method = renamed
    methods = surface["modules"][module]["symbols"][owner]["methods"]
    methods[f"{method}_renamed"] = methods.pop(method)
    assert _check() == 1


def test_a_hand_edit_is_refused_until_the_file_is_regenerated(checkout: Path, surface: dict[str, Any]) -> None:
    with (checkout / "llms.txt").open("a", encoding="utf-8") as file:
        file.write("One more hint.\n")
    assert _check() == 1
    assert gen_llms.main([]) == 0
    assert _check() == 0


def test_a_link_to_a_page_that_is_gone_is_refused(
    checkout: Path, surface: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    (checkout / "docs/auth.md").unlink()
    assert _check() == 1
    assert "docs/auth.md" in capsys.readouterr().err


def test_a_link_out_of_the_repository_is_refused(
    checkout: Path, surface: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    with (checkout / "scripts/llms_header.md").open("a", encoding="utf-8") as header:
        header.write("\n[Elsewhere](https://example.com/page)\n")
    assert gen_llms.main([]) == 1
    assert "https://example.com/page" in capsys.readouterr().err


def test_the_file_may_not_grow_past_its_limit(
    checkout: Path, surface: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    with (checkout / "scripts/llms_header.md").open("a", encoding="utf-8") as header:
        header.write("\nOne more line.\n" * gen_llms.MAX_LINES)
    assert gen_llms.main([]) == 1
    assert "shorten" in capsys.readouterr().err


def test_the_documentation_site_serves_the_file() -> None:
    assert (_ROOT / "docs/llms.txt").read_bytes() == (_ROOT / "llms.txt").read_bytes()
