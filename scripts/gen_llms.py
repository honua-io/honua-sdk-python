#!/usr/bin/env python3
"""Generate ``docs/llms.txt``, the index that tells a coding agent how to use the SDK.

It joins the hand-written ``scripts/llms_header.md``, the pages listed in
``docs/SUMMARY.md`` and the public API that ``compatibility_gate.py`` collects.
In the header, ``{module:name}`` stands for the signature of a public function,
class or method.

Usage::

    python scripts/gen_llms.py          # regenerate llms.txt
    python scripts/gen_llms.py --check  # fail when llms.txt is stale or has a broken link
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

try:
    from scripts.compatibility_gate import collect_public_api_surface
except ModuleNotFoundError:
    from compatibility_gate import collect_public_api_surface

ROOT = Path(__file__).resolve().parents[1]
OUTPUT_PATH = ROOT / "docs" / "llms.txt"
HEADER_PATH = ROOT / "scripts" / "llms_header.md"
SUMMARY_PATH = ROOT / "docs" / "SUMMARY.md"
MAX_LINES = 199

_PAGES_URL = "https://raw.githubusercontent.com/honua-io/honua-sdk-python/trunk/"
_CALL = re.compile(r"\{([\w.]+):([\w.]+)\}")
_LINK = re.compile(r"\]\(([^)\s]+)\)")
_SUMMARY_LINE = re.compile(r"\* \[(?P<title>.+)\]\((?P<page>.+)\)")
_UNLISTED_PAGES = ("audit/", "contributor/")
_METHODS_FOR_OWN_LINE = 10


class LlmsError(ValueError):
    """The header, the documentation summary and the public API do not fit together."""


def render(surface: Mapping[str, Any], header: str, summary: str) -> str:
    """Return the text of ``llms.txt``."""
    modules = surface["modules"]
    calls = _CALL.sub(lambda match: f"`{_describe_call(modules, match[1], match[2])}`", header)
    lines = [calls.rstrip(), "", "## Documentation", "", *_page_links(summary), "", "## Public API", ""]
    lines += [
        "Every public function, and every method and property of a public class, by module.",
        "",
        *_module_lines(modules),
    ]
    text = "\n".join(lines).rstrip() + "\n"
    line_count = len(text.splitlines())
    if line_count > MAX_LINES:
        raise LlmsError(f"llms.txt has {line_count} lines; shorten scripts/llms_header.md to stay within {MAX_LINES}.")
    return text


def _describe_call(modules: Mapping[str, Any], module: str, name: str) -> str:
    owner, _, method = name.partition(".")
    symbol = modules.get(module, {}).get("symbols", {}).get(owner)
    if symbol is not None and method:
        symbol = symbol.get("methods", {}).get(method)
    if symbol is None or "signature" not in symbol:
        raise LlmsError(f"scripts/llms_header.md names {module}:{name}, which is not a call of the public API.")
    return f"{module}.{name}{_without_annotations(symbol['signature'])}"


def _without_annotations(signature: str) -> str:
    function = ast.parse(f"def call{signature}: ...").body[0]
    assert isinstance(function, ast.FunctionDef)
    parameters = function.args
    if parameters.args and parameters.args[0].arg in {"self", "cls"}:
        del parameters.args[0]
    for parameter in (*parameters.args, *parameters.kwonlyargs, parameters.vararg, parameters.kwarg):
        if parameter is not None:
            parameter.annotation = None
    return f"({ast.unparse(parameters)})"


def _page_links(summary: str) -> Iterator[str]:
    for line in summary.splitlines():
        entry = _SUMMARY_LINE.fullmatch(line)
        if entry and not entry["page"].startswith(_UNLISTED_PAGES):
            yield f"- [{entry['title']}]({_PAGES_URL}docs/{entry['page']})"


def _module_lines(modules: Mapping[str, Any]) -> Iterator[str]:
    """Describe each module once. A name that several modules export belongs to the first of them."""
    described: set[tuple[str, str]] = set()
    for module, contents in modules.items():
        symbols = {
            name: symbol
            for name, symbol in contents["symbols"].items()
            if (symbol.get("module", module), symbol.get("qualname", name)) not in described
        }
        described |= {(symbol.get("module", module), symbol.get("qualname", name)) for name, symbol in symbols.items()}
        lines = [*_function_lines(symbols), *_class_lines(symbols)]
        if lines:
            yield from (f"### {module}", *lines)


def _function_lines(symbols: Mapping[str, Any]) -> Iterator[str]:
    functions = [name for name, symbol in symbols.items() if symbol["kind"] == "function"]
    if functions:
        yield f"- Functions: {', '.join(functions)}"


def _class_lines(symbols: Mapping[str, Any]) -> Iterator[str]:
    """Give a class with many methods its own line, and join the smaller classes in one."""
    small_classes: list[str] = []
    for name, symbol in symbols.items():
        methods = list(symbol.get("methods", ()))
        twin = symbols.get(name.removeprefix("Async"), {}) if name.startswith("Async") else {}
        if not methods or methods == list(twin.get("methods", ())):
            continue
        if len(methods) >= _METHODS_FOR_OWN_LINE:
            yield f"- {name}: {', '.join(methods)}"
        else:
            small_classes.append(f"{name} ({', '.join(methods)})")
    if small_classes:
        yield f"- Smaller classes: {'; '.join(small_classes)}"


def find_broken_links(text: str) -> list[str]:
    """Return the links of *text* that do not lead to a file of this repository."""
    return [
        link
        for link in _LINK.findall(text)
        if not link.startswith(_PAGES_URL) or not (ROOT / link.removeprefix(_PAGES_URL)).is_file()
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="fail when llms.txt is stale or has a broken link")
    arguments = parser.parse_args(argv)
    try:
        text = render(
            collect_public_api_surface(),
            HEADER_PATH.read_text(encoding="utf-8"),
            SUMMARY_PATH.read_text(encoding="utf-8"),
        )
    except LlmsError as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    broken = find_broken_links(text)
    if broken:
        print(f"::error::llms.txt links to pages that do not exist: {', '.join(broken)}", file=sys.stderr)
        return 1
    if not arguments.check:
        OUTPUT_PATH.write_text(text, encoding="utf-8")
        return 0
    if not OUTPUT_PATH.is_file() or OUTPUT_PATH.read_text(encoding="utf-8") != text:
        print("::error::llms.txt is stale. Run `python scripts/gen_llms.py` and commit the result.", file=sys.stderr)
        return 1
    print("llms.txt is current.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
