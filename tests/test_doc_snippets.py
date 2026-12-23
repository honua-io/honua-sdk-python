"""Every Python example in the documentation matches the packages it documents."""

from __future__ import annotations

from pathlib import Path

from _doc_examples import example_problems, python_blocks, run_git, tracked_pages

ROOT = Path(__file__).resolve().parents[1]
_CONNECT = "from honua_sdk import async_connect, connect\nclient = connect('https://demo.honua.io')\n"


def _page(*blocks: str) -> str:
    return "\n".join(f"# Page\n\n```python\n{block.rstrip()}\n```\n" for block in blocks)


def test_documented_examples_match_the_installed_packages(tmp_path: Path) -> None:
    pages = tracked_pages(ROOT)
    assert {"README.md", "INSTALL.md", "packages/honua-sdk/README.md"} <= set(pages)
    problems = example_problems(pages, tmp_path)
    assert not problems, (
        "Repair these examples. When a block needs names from the reader's own code, start it with "
        "'# Fragment. Needs name: Type; other: Type':\n" + "\n".join(problems)
    )


def test_a_broken_example_is_reported_at_its_line(tmp_path: Path) -> None:
    broken = {
        "import.md": ("from honua_sdk import HonuaPortalClient", 4, "HonuaPortalClient"),
        "module.md": ("import honua_invented", 4, "honua_invented"),
        "constructor.md": ("from honua_sdk import Query\n\nQuery(where='1=1', out_fields=['*'])", 6, "out_fields"),
        "method.md": (f"{_CONNECT}client.layer('zoning', 2).query(where='1=1', out_fields=['*'])", 6, "out_fields"),
        "grpc.md": (
            "from honua_sdk.grpc import QueryFeaturesRequest\nQueryFeaturesRequest(service_id='s', result_record_count=10)",
            5,
            "result_record_count",
        ),
        "await.md": (f"{_CONNECT}async with await async_connect('https://a.example') as c:\n    pass", 6, "redundant"),
        "undefined.md": ("print(client.list_services())", 4, "client"),
        "fragment.md": ("# Fragment. Needs client: HonuaClient\nclient.invented()", 5, "invented"),
        "syntax.md": ("result = = 1", 4, "syntax"),
    }
    problems = example_problems({page: _page(code) for page, (code, _, _) in broken.items()}, tmp_path)
    assert {problem.split(": ")[0] for problem in problems} == {f"{page}:{line}" for page, (_, line, _) in broken.items()}
    for page, (_, line, message) in broken.items():
        assert any(problem.startswith(f"{page}:{line}: ") and message in problem for problem in problems), page


def test_correct_examples_have_no_problems(tmp_path: Path) -> None:
    pages = {
        "blocks-share-names.md": _page(
            _CONNECT, "layer = client.layer('zoning', 2)", "async with async_connect('https://a.example') as c:\n    pass"
        ),
        "fragment.md": _page(
            "# Fragment. Needs client: HonuaClient; done: Callable[[dict[str, Any]], None]\ndone(client.list_services())"
        ),
    }
    assert example_problems(pages, tmp_path) == []


def test_indented_blocks_are_found() -> None:
    assert python_blocks("1. Step\n\n    ```python\n    value = 1\n    ```\n") == [(4, "value = 1\n")]


def test_every_tracked_page_but_the_release_history_is_found(tmp_path: Path) -> None:
    (tmp_path / "guide").mkdir()
    (tmp_path / "guide" / "new.md").write_text("text", encoding="utf-8")
    run_git(tmp_path, "init", "-q")
    (tmp_path / "CHANGELOG.md").write_text("text", encoding="utf-8")
    run_git(tmp_path, "add", ".")
    assert tracked_pages(tmp_path) == {"guide/new.md": "text"}
