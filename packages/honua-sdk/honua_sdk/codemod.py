"""Deterministic, comment-preserving codemod for major Honua SDK API renames.

Uses stdlib :mod:`ast` and :mod:`tokenize` so it requires no third-party
dependencies while preserving formatting, comments, quotes, and unrelated code.
"""

from __future__ import annotations

import argparse
import ast
import difflib
import io
import sys
import tokenize
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

PARAMETER_RENAMES: dict[str, str] = {
    "outFields": "fields",
    "out_fields": "fields",
    "returnGeometry": "includeGeometry",
    "return_geometry": "include_geometry",
    "outSr": "crs",
    "out_sr": "crs",
}

METHOD_RENAMES: dict[str, str] = {
    "exportWebMap": "exportMap",
    "export_web_map": "export_map",
}

COMPAT_TARGET_MODULE = "honua_sdk.compat"
LEGACY_IMPORT_NAMES: frozenset[str] = frozenset({"HonuaPortalClient"})
LEGACY_IMPORT_SOURCES: frozenset[str] = frozenset(
    {"honua_sdk", "honua_sdk.portal", "honua_sdk.protocols"}
)

_SKIP_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".hg",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".venv",
        "__pycache__",
        "node_modules",
        "venv",
    }
)


@dataclass(frozen=True, slots=True)
class Diagnostic:
    """Manual-review notice emitted when a transform needs human verification."""

    path: str
    line: int
    col: int
    code: str
    message: str

    def format(self) -> str:
        return f"{self.path}:{self.line}:{self.col}: [{self.code}] {self.message}"


@dataclass(frozen=True, slots=True)
class FileResult:
    """Result of transforming a single Python source file."""

    path: Path
    original: str
    updated: str
    changes: int
    diagnostics: tuple[Diagnostic, ...] = ()

    @property
    def changed(self) -> bool:
        return self.updated != self.original

    def unified_diff(self) -> str:
        if not self.changed:
            return ""
        return "".join(
            difflib.unified_diff(
                self.original.splitlines(keepends=True),
                self.updated.splitlines(keepends=True),
                fromfile=f"a/{self.path}",
                tofile=f"b/{self.path}",
            )
        )


@dataclass(frozen=True, slots=True)
class _Replacement:
    start: int
    end: int
    text: str


@dataclass(frozen=True, slots=True)
class _TokenIndex:
    offsets: list[int]
    by_start: dict[tuple[int, int], tokenize.TokenInfo]
    by_end: dict[tuple[int, int], tokenize.TokenInfo]

    def to_offset(self, lineno: int, col: int) -> int:
        return self.offsets[lineno - 1] + col


def _build_token_index(source: str) -> _TokenIndex:
    lines = source.splitlines(keepends=True)
    offsets: list[int] = []
    pos = 0
    for line in lines:
        offsets.append(pos)
        pos += len(line)
    offsets.append(pos)

    by_start: dict[tuple[int, int], tokenize.TokenInfo] = {}
    by_end: dict[tuple[int, int], tokenize.TokenInfo] = {}
    for tok in tokenize.generate_tokens(io.StringIO(source).readline):
        if tok.type == tokenize.NAME:
            by_start[tok.start] = tok
            by_end[tok.end] = tok
    return _TokenIndex(offsets=offsets, by_start=by_start, by_end=by_end)


def _format_alias(alias: ast.alias) -> str:
    return f"{alias.name} as {alias.asname}" if alias.asname else alias.name


def _import_replacement(
    node: ast.ImportFrom,
    source: str,
    index: _TokenIndex,
) -> _Replacement | None:
    if node.level != 0 or node.module not in LEGACY_IMPORT_SOURCES:
        return None
    if node.end_lineno is None or node.end_col_offset is None:
        return None

    legacy = [alias for alias in node.names if alias.name in LEGACY_IMPORT_NAMES]
    if not legacy:
        return None
    remaining = [alias for alias in node.names if alias.name not in LEGACY_IMPORT_NAMES]

    line_start = index.to_offset(node.lineno, 0)
    stmt_start = index.to_offset(node.lineno, node.col_offset)
    stmt_end = index.to_offset(node.end_lineno, node.end_col_offset)
    indent = source[line_start:stmt_start]

    legacy_stmt = f"from {COMPAT_TARGET_MODULE} import {', '.join(_format_alias(a) for a in legacy)}"
    if not remaining:
        return _Replacement(start=stmt_start, end=stmt_end, text=legacy_stmt)

    kept_stmt = f"from {node.module} import {', '.join(_format_alias(a) for a in remaining)}"
    return _Replacement(start=stmt_start, end=stmt_end, text=f"{kept_stmt}\n{indent}{legacy_stmt}")


def _call_replacements(
    node: ast.Call,
    index: _TokenIndex,
    path_str: str,
) -> tuple[list[_Replacement], list[Diagnostic]]:
    existing_args = {kw.arg for kw in node.keywords if kw.arg is not None}
    replacements: list[_Replacement] = []
    diagnostics: list[Diagnostic] = []
    for kw in node.keywords:
        if kw.arg is None:
            diagnostics.append(
                Diagnostic(
                    path=path_str,
                    line=node.lineno,
                    col=node.col_offset + 1,
                    code="DYNAMIC_KWARGS",
                    message="Call uses **kwargs unpacking; verify legacy parameter names manually.",
                )
            )
            continue
        target = PARAMETER_RENAMES.get(kw.arg)
        if target is None:
            continue
        if target in existing_args:
            diagnostics.append(
                Diagnostic(
                    path=path_str,
                    line=kw.lineno,
                    col=kw.col_offset + 1,
                    code="KW_COLLISION",
                    message=f"Skipping rename '{kw.arg}' -> '{target}' because '{target}' is already passed.",
                )
            )
            continue
        tok = index.by_start.get((kw.lineno, kw.col_offset))
        if tok is not None and tok.string == kw.arg:
            start = index.to_offset(*tok.start)
            end = index.to_offset(*tok.end)
            replacements.append(_Replacement(start=start, end=end, text=target))
            existing_args.add(target)
    return replacements, diagnostics


def _attribute_replacement(node: ast.Attribute, index: _TokenIndex) -> _Replacement | None:
    target = METHOD_RENAMES.get(node.attr)
    if target is None or node.end_lineno is None or node.end_col_offset is None:
        return None
    tok = index.by_end.get((node.end_lineno, node.end_col_offset))
    if tok is None or tok.string != node.attr:
        return None
    return _Replacement(
        start=index.to_offset(*tok.start),
        end=index.to_offset(*tok.end),
        text=target,
    )


def _apply_replacements(source: str, replacements: Sequence[_Replacement]) -> str:
    updated = source
    last_start = len(source) + 1
    for rep in sorted(replacements, key=lambda item: (item.start, item.end), reverse=True):
        if rep.end > last_start:
            continue
        updated = updated[: rep.start] + rep.text + updated[rep.end :]
        last_start = rep.start
    return updated


def transform_source(source: str, *, path: str = "<string>") -> FileResult:
    """Transform Python source text and return updated code plus diagnostics."""
    try:
        tree = ast.parse(source, filename=path)
    except SyntaxError as exc:
        diag = Diagnostic(
            path=path,
            line=exc.lineno or 1,
            col=exc.offset or 1,
            code="SYNTAX_ERROR",
            message=f"Skipped unparseable file: {exc.msg}",
        )
        return FileResult(path=Path(path), original=source, updated=source, changes=0, diagnostics=(diag,))

    index = _build_token_index(source)
    replacements: list[_Replacement] = []
    diagnostics: list[Diagnostic] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            rep = _import_replacement(node, source, index)
            if rep is not None:
                replacements.append(rep)
        elif isinstance(node, ast.Call):
            call_reps, call_diags = _call_replacements(node, index, path)
            replacements.extend(call_reps)
            diagnostics.extend(call_diags)
        elif isinstance(node, ast.Attribute):
            rep = _attribute_replacement(node, index)
            if rep is not None:
                replacements.append(rep)

    updated = _apply_replacements(source, replacements)
    diagnostics.sort(key=lambda item: (item.line, item.col, item.code))
    return FileResult(
        path=Path(path),
        original=source,
        updated=updated,
        changes=len(replacements),
        diagnostics=tuple(diagnostics),
    )


def iter_python_files(target: Path) -> list[Path]:
    """Return sorted Python files under a file or directory target."""
    if target.is_file():
        return [target] if target.suffix == ".py" else []
    files: list[Path] = []
    for candidate in target.rglob("*.py"):
        if any(part in _SKIP_DIRS for part in candidate.relative_to(target).parts):
            continue
        if candidate.is_file():
            files.append(candidate)
    files.sort()
    return files


def preview_codemod(target: Path) -> list[FileResult]:
    """Run the upgrade codemod in dry-run mode without modifying files."""
    results: list[FileResult] = []
    for path in iter_python_files(target):
        source = path.read_text(encoding="utf-8")
        results.append(transform_source(source, path=str(path)))
    return results


def apply_codemod(target: Path) -> list[FileResult]:
    """Run the upgrade codemod and rewrite changed files in place."""
    results = preview_codemod(target)
    for item in results:
        if item.changed:
            item.path.write_text(item.updated, encoding="utf-8")
    return results


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser for ``honua_sdk.codemod``."""
    parser = argparse.ArgumentParser(
        prog="honua-codemod",
        description="Rewrite legacy Honua SDK parameter, method, and import names.",
    )
    parser.add_argument("target", type=Path, help="Python file or directory to process.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview unified diffs without modifying files (default).",
    )
    mode.add_argument(
        "--write",
        "-w",
        action="store_true",
        help="Rewrite modified files in place.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Exit with status 1 if any file would be modified.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for the Honua SDK upgrade codemod."""
    args = build_parser().parse_args(argv)
    if not args.target.exists():
        sys.stderr.write(f"error: path does not exist: {args.target}\n")
        return 2

    results = apply_codemod(args.target) if args.write else preview_codemod(args.target)
    changed_files = [item for item in results if item.changed]
    for item in results:
        for diag in item.diagnostics:
            sys.stderr.write(f"{diag.format()}\n")
        if not args.write and item.changed:
            sys.stdout.write(item.unified_diff())

    mode_label = "updated" if args.write else "would update"
    sys.stdout.write(f"{mode_label} {len(changed_files)} file(s) out of {len(results)} scanned.\n")
    if args.check and changed_files:
        return 1
    return 0


__all__ = [
    "COMPAT_TARGET_MODULE",
    "LEGACY_IMPORT_NAMES",
    "LEGACY_IMPORT_SOURCES",
    "METHOD_RENAMES",
    "PARAMETER_RENAMES",
    "Diagnostic",
    "FileResult",
    "apply_codemod",
    "build_parser",
    "iter_python_files",
    "main",
    "preview_codemod",
    "transform_source",
]


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
