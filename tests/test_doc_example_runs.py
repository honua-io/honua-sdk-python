"""Every Python example in the documentation runs against an offline server."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from _doc_examples import python_blocks, tracked_pages
from _doc_runs import Reader, run_page

_LIBRARIES = (
    "duckdb",
    "geopandas",
    "grpc",
    "langchain_core",
    "lonboard",
    "matplotlib",
    "mcp",
    "polars",
    "pydantic_ai",
    "rioxarray",
    "websockets",
)
for _library in _LIBRARIES:
    pytest.importorskip(_library)

from doc_server.routes import OfflineServer
from doc_server.session import ENVIRONMENT, offline_session, reader_names, write_reader_files

_TRACKED = tracked_pages(Path(__file__).resolve().parents[1])
_PAGES = {page: text for page, text in _TRACKED.items() if python_blocks(text)}


@pytest.fixture
def server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[OfflineServer]:
    for name, value in ENVIRONMENT.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("HONUA_GP_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.chdir(tmp_path)
    write_reader_files(tmp_path)
    with offline_session() as offline_server:
        yield offline_server


@pytest.mark.parametrize("page", _PAGES)
def test_every_example_of_the_page_runs(page: str, server: OfflineServer) -> None:
    problems = run_page(page, _PAGES[page], Reader(reader_names, server.unanswered))
    assert not problems, "Repair these examples, or give the offline server an answer:\n" + "\n".join(problems)
