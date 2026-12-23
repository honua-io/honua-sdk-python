"""Type-check the Python examples of the documentation against the installed packages."""

from __future__ import annotations

import ast
import builtins
import re
import shutil
import subprocess
import sys
import textwrap
from collections.abc import Mapping
from pathlib import Path

_PYTHON_FENCE = re.compile(
    r"^(?P<indent>[ \t]*)(?P<fence>`{3,}|~{3,})[ \t]*(?:python3?|py)\b[^\n]*\n(?P<code>.*?)^(?P=indent)(?P=fence)[ \t]*$",
    re.DOTALL | re.MULTILINE | re.IGNORECASE,
)
RELEASE_HISTORY = "CHANGELOG.md"
"""Written by the release automation, and its examples show the API of the release they belong to."""
_FRAGMENT_LABEL = re.compile(r"^# Fragment\. Needs (?P<needs>.+)$", re.MULTILINE)
_TOP_LEVEL_AWAIT = ast.PyCF_ALLOW_TOP_LEVEL_AWAIT
_TYPE_NAME = re.compile(r"[A-Za-z_]\w*")
_REPORTED_LINE = re.compile(r"^(?P<module>\w+)\.py:(?P<line>\d+): (?P<message>error: .*)$")
_SETTINGS = """\
[mypy]
strict = True
allow_redefinition = True
disable_error_code = no-redef

[mypy-duckdb.*,folium.*,geopandas.*,grpc.*,langchain_core.*,lonboard.*,matplotlib.*,mcp.*,numpy.*,opentelemetry.*,polars.*,pyarrow.*,pydantic_ai.*,rioxarray.*,shapely.*,xarray.*,zarr.*]
follow_imports = skip
ignore_missing_imports = True
"""


def run_git(root: Path, *arguments: str) -> str:
    """Run git in *root* and return what it prints."""
    command = [shutil.which("git") or "git", "-C", str(root), *arguments]
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout  # noqa: S603 -- fixed git command


def tracked_pages(root: Path) -> dict[str, str]:
    """Return the text of every tracked Markdown file but the release history, keyed by its repository path."""
    listing = run_git(root, "ls-files", "-z", "*.md")
    return {name: (root / name).read_text(encoding="utf-8") for name in listing.split("\0") if name and name != RELEASE_HISTORY}


def python_blocks(text: str) -> list[tuple[int, str]]:
    """Return the first line number and the code of each Python block of a page."""
    return [
        (text.count("\n", 0, match.start("code")) + 1, textwrap.dedent(match["code"]))
        for match in _PYTHON_FENCE.finditer(text)
    ]


def _declared_type(annotation: str) -> str:
    def qualify(match: re.Match[str]) -> str:
        name = match[0]
        if hasattr(builtins, name):
            return name
        return f"_typing.{name}" if name in {"Any", "Callable"} else f"_sdk.{name}"

    return _TYPE_NAME.sub(qualify, annotation)


def fragment_needs(line: str) -> dict[str, str]:
    """Return the names, with their types, that the label at the start of *line* asks the reader to supply."""
    label = _FRAGMENT_LABEL.match(line)
    needs = (need.partition(":") for need in label["needs"].split(";")) if label else ()
    return {name.strip(): annotation.strip() for name, _, annotation in needs}


def _declare_needs(line: str) -> str:
    """Turn the label of a fragment into the declarations of the names its reader must supply."""
    needs = fragment_needs(line)
    if not needs:
        return line
    casts = [f"{name} = _typing.cast({_declared_type(annotation)!r}, None)" for name, annotation in needs.items()]
    return "; ".join(["import typing as _typing", "import honua_sdk as _sdk", *casts])


def _page_module(blocks: list[tuple[int, str]]) -> str:
    """Join the blocks of a page into one coroutine, with every statement on its line of the page."""
    lines = ["async def _page() -> None:"]
    for first_line, code in blocks:
        lines.extend([""] * (first_line - 1 - len(lines)))
        lines.extend(f"    {_declare_needs(line)}" if line.strip() else "" for line in code.splitlines())
    return "\n".join([*lines, "    pass", ""])


def _redundant_awaits(code: str, page: str, first_line: int) -> list[str]:
    """``async_connect`` is itself a context manager; awaiting it as well is noise a reader would copy."""
    tree = compile(code, page, "exec", flags=_TOP_LEVEL_AWAIT | ast.PyCF_ONLY_AST)
    entered = [item.context_expr for node in ast.walk(tree) if isinstance(node, ast.AsyncWith) for item in node.items]
    return [
        f"{page}:{first_line - 1 + expression.lineno}: error: redundant 'async with await async_connect(...)'"
        for expression in entered
        if isinstance(expression, ast.Await) and ast.unparse(expression.value).startswith("async_connect(")
    ]


def example_problems(pages: Mapping[str, str], workspace: Path) -> list[str]:
    """Return ``page:line: message`` for every example that does not match the installed packages."""
    problems: list[str] = []
    page_of_module: dict[str, str] = {}
    for index, (page, text) in enumerate(pages.items()):
        blocks = python_blocks(text)
        parsed = []
        for first_line, code in blocks:
            try:
                problems.extend(_redundant_awaits(code, page, first_line))
            except SyntaxError as error:
                problems.append(f"{page}:{first_line - 1 + (error.lineno or 1)}: error: {error.msg}")
            else:
                parsed.append((first_line, code))
        if parsed:
            page_of_module[f"page_{index}"] = page
            (workspace / f"page_{index}.py").write_text(_page_module(parsed), encoding="utf-8")
    return problems + (_type_problems(page_of_module, workspace) if page_of_module else [])


def _type_problems(page_of_module: Mapping[str, str], workspace: Path) -> list[str]:
    settings = workspace / "mypy.ini"
    settings.write_text(_SETTINGS, encoding="utf-8")
    command = [sys.executable, "-m", "mypy", "--no-color-output", "--config-file", settings.name, "--no-error-summary", "--no-pretty"]
    check = subprocess.run(  # noqa: S603 -- type-checks generated files without running them
        [*command, *(f"{module}.py" for module in page_of_module)],
        cwd=workspace,
        capture_output=True,
        text=True,
        check=False,
    )
    reported = [match for line in check.stdout.splitlines() if (match := _REPORTED_LINE.match(line))]
    if check.returncode != 0 and not reported:
        raise RuntimeError(f"mypy could not check the documentation examples:\n{check.stdout}{check.stderr}")
    return [f"{page_of_module[match['module']]}:{match['line']}: {match['message']}" for match in reported]
