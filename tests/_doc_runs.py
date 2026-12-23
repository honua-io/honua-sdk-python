"""Run the Python examples of a documentation page in order, as a reader who pastes them would."""

from __future__ import annotations

import ast
import asyncio
import builtins
import inspect
import traceback
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import FunctionType, TracebackType
from typing import Any

from _doc_examples import fragment_needs, python_blocks

_BODY_STARTED = "_doc_body_started"
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_STATEMENTS_WITH_A_BODY = (*_FUNCTIONS, ast.For, ast.AsyncFor, ast.While)


class _BodyMarker(ast.NodeTransformer):
    """Make every function and loop note its line when its body starts."""

    def __init__(self) -> None:
        self.lines: set[int] = set()

    def visit(self, node: ast.AST) -> ast.AST:
        self.generic_visit(node)
        if isinstance(node, _STATEMENTS_WITH_A_BODY):
            self.lines.add(node.lineno)
            after_docstring = int(isinstance(node, _FUNCTIONS) and ast.get_docstring(node) is not None)
            node.body.insert(after_docstring, ast.parse(f"{_BODY_STARTED}({node.lineno})").body[0])
        return node


def _line_in_page(error: BaseException, page: str) -> int:
    lines = [frame.lineno for frame in traceback.extract_tb(error.__traceback__) if frame.filename == page and frame.lineno]
    return lines[-1] if lines else 1


def _run_block(source: str, page: str, names: dict[str, Any]) -> list[int]:
    """Run one block and return the lines of the functions and loops whose bodies never ran."""
    tree = compile(source, page, "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT | ast.PyCF_ONLY_AST)
    marker = _BodyMarker()
    marked = ast.fix_missing_locations(marker.visit(tree))
    started: set[int] = set()
    names[_BODY_STARTED] = started.add
    outcome = FunctionType(compile(marked, page, "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT), names)()
    if inspect.iscoroutine(outcome):
        asyncio.run(outcome)
    return sorted(marker.lines - started)


class _FailureReport:
    """Adds the error that ends its block to *problems*, and lets the next example run."""

    def __init__(self, page: str, problems: list[str]) -> None:
        self._page = page
        self._problems = problems

    def __enter__(self) -> None:
        return None

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, _trace: TracebackType | None) -> bool:
        if kind is None or error is None or not issubclass(kind, Exception | SystemExit):
            return False
        self._problems.append(f"{self._page}:{_line_in_page(error, self._page)}: {kind.__name__}: {error}")
        return True


@dataclass(frozen=True)
class Reader:
    """Supplies what an example takes from its surroundings.

    *names* makes the values that a fragment takes from the reader's own code. *unanswered* is
    where the offline server lists the requests it has no answer for, because an example can
    catch the error such a request causes.
    """

    names: Mapping[str, Callable[[], Any]]
    unanswered: list[str]


def run_page(page: str, text: str, reader: Reader) -> list[str]:
    """Run every example of a page, sharing names from block to block, and return the problems found."""
    names: dict[str, Any] = {"__name__": "__main__", "__builtins__": builtins}
    problems: list[str] = []
    for first_line, code in python_blocks(text):
        needs = fragment_needs(code)
        unknown = sorted(needs.keys() - reader.names.keys())
        if unknown:
            problems.append(f"{page}:{first_line}: no value to run this fragment with: {', '.join(unknown)}")
            continue
        names.update({name: reader.names[name]() for name in needs})
        with _FailureReport(page, problems):
            idle = _run_block("\n" * (first_line - 1) + code, page, names)
            problems.extend(f"{page}:{line}: the body of this function or loop never ran" for line in idle)
        problems.extend(f"{page}:{first_line}: the offline server has no answer for {request}" for request in reader.unanswered)
        reader.unanswered.clear()
    return problems
