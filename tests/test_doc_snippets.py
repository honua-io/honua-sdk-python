"""Smoke tests validating imports, syntax, and call signatures in front-door docs."""

from __future__ import annotations

import ast
import importlib
import inspect
import re
from pathlib import Path
from typing import Any

import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk._endpoints import ColumnarQueryOptions, ParquetQueryOptions
from honua_sdk._source_columnar import LayerSourceOptions, QueryOptions
from honua_sdk.grpc._client import GrpcAuthOptions
from honua_sdk.models import Result
from honua_sdk.source import AsyncSource, Source

ROOT = Path(__file__).resolve().parents[1]
FRONT_DOOR_DOCS: tuple[Path, ...] = (
    ROOT / "README.md",
    ROOT / "docs" / "quickstart.md",
    ROOT / "docs" / "native-data-paths.md",
    ROOT / "docs" / "branch-versioning.md",
    ROOT / "docs" / "offline-replica-sync.md",
    ROOT / "docs" / "terrain-and-vector-tiles.md",
    ROOT / "docs" / "printing-and-static-maps.md",
    ROOT / "docs" / "temporal-h3-and-realtime.md",
    ROOT / "docs" / "admin-alerts-webhooks-schedules.md",
    ROOT / "docs" / "ai-adapters-and-local-io.md",
)

_PYTHON_FENCE_RE = re.compile(r"```python[^\n]*\n(.*?)```", re.DOTALL)
_UNPACK_TYPEDDICTS: dict[str, type[Any]] = {
    "QueryOptions": QueryOptions,
    "LayerSourceOptions": LayerSourceOptions,
    "ColumnarQueryOptions": ColumnarQueryOptions,
    "ParquetQueryOptions": ParquetQueryOptions,
    "GrpcAuthOptions": GrpcAuthOptions,
}


def _extract_python_blocks(path: Path) -> list[tuple[int, str]]:
    text = path.read_text(encoding="utf-8")
    return [
        (text[: match.start()].count("\n") + 1, match.group(1))
        for match in _PYTHON_FENCE_RE.finditer(text)
    ]


def _typeddict_keys(td_cls: type[Any]) -> set[str]:
    keys: set[str] = set()
    for base in td_cls.__mro__:
        keys.update(getattr(base, "__annotations__", {}).keys())
    return keys


def _allowed_keywords(target: Any) -> set[str] | None:
    """Return allowed keyword argument names for *target*, or ``None`` if open ``**kwargs``."""
    sig = inspect.signature(target)
    allowed: set[str] = set()
    for param in sig.parameters.values():
        if param.kind is inspect.Parameter.VAR_KEYWORD:
            ann = str(param.annotation)
            matched = [td_cls for td_name, td_cls in _UNPACK_TYPEDDICTS.items() if td_name in ann]
            if not matched:
                return None
            for td_cls in matched:
                allowed.update(_typeddict_keys(td_cls))
        elif param.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY):
            allowed.add(param.name)
    return allowed


def _resolve_method_owner(node: ast.expr, var_types: dict[str, type[Any]]) -> type[Any] | None:
    if isinstance(node, ast.Name):
        return var_types.get(node.id)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        owner = _resolve_method_owner(node.func.value, var_types)
        attr = node.func.attr
        if owner in (HonuaClient, AsyncHonuaClient) and attr in ("layer", "collection", "source"):
            return AsyncSource if owner is AsyncHonuaClient else Source
        if owner in (HonuaClient, AsyncHonuaClient) and attr == "with_options":
            return owner
        if owner in (Source, AsyncSource) and attr == "query":
            return Result
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        if node.func.id in ("connect", "HonuaClient"):
            return HonuaClient
        if node.func.id in ("async_connect", "AsyncHonuaClient"):
            return AsyncHonuaClient
    return None


def _track_bindings(tree: ast.AST, imported: dict[str, Any]) -> dict[str, type[Any]]:
    var_types: dict[str, type[Any]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.With | ast.AsyncWith):
            for item in node.items:
                if isinstance(item.optional_vars, ast.Name):
                    inferred = _resolve_method_owner(item.context_expr, var_types)
                    if inferred is not None:
                        var_types[item.optional_vars.id] = inferred
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            inferred = _resolve_method_owner(node.value, var_types)
            if inferred is not None:
                var_types[node.targets[0].id] = inferred
            elif isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name):
                sym = imported.get(node.value.func.id)
                if isinstance(sym, type):
                    var_types[node.targets[0].id] = sym
    return var_types


def _collect_honua_imports(tree: ast.AST, label: str) -> tuple[dict[str, Any], list[str]]:
    imported: dict[str, Any] = {}
    errors: list[str] = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.ImportFrom) and node.module and node.module.startswith(("honua_sdk", "honua_admin"))):
            continue
        try:
            module = importlib.import_module(node.module)
        except ImportError as exc:
            errors.append(f"{label}: cannot import module {node.module!r}: {exc}")
            continue
        for alias in node.names:
            if not hasattr(module, alias.name):
                errors.append(f"{label}: {node.module!r} has no attribute {alias.name!r}")
            else:
                imported[alias.asname or alias.name] = getattr(module, alias.name)
    return imported, errors


def _check_async_connect_usage(tree: ast.AST, label: str) -> list[str]:
    errors: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.AsyncWith):
            continue
        for item in node.items:
            expr = item.context_expr
            if (
                isinstance(expr, ast.Await)
                and isinstance(expr.value, ast.Call)
                and isinstance(expr.value.func, ast.Name)
                and expr.value.func.id == "async_connect"
            ):
                errors.append(f"{label}: redundant 'async with await async_connect(...)'")
    return errors


def _resolve_call_target(
    node: ast.Call,
    imported: dict[str, Any],
    var_types: dict[str, type[Any]],
) -> tuple[Any, str]:
    if isinstance(node.func, ast.Name) and node.func.id in imported:
        return imported[node.func.id], node.func.id
    if isinstance(node.func, ast.Attribute):
        owner = _resolve_method_owner(node.func.value, var_types)
        if owner is not None and hasattr(owner, node.func.attr):
            return getattr(owner, node.func.attr), f"{owner.__name__}.{node.func.attr}"
    return None, ""


def _check_call_keywords(
    tree: ast.AST,
    context: tuple[dict[str, Any], dict[str, type[Any]]],
    label: str,
) -> list[str]:
    imported, var_types = context
    errors: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        kw_names = [kw.arg for kw in node.keywords if kw.arg is not None]
        if not kw_names:
            continue
        target, call_desc = _resolve_call_target(node, imported, var_types)
        if target is None or not callable(target):
            continue
        allowed = _allowed_keywords(target)
        if allowed is None:
            continue
        errors.extend(
            f"{label}: {call_desc}() received unknown keyword argument {kw_name!r}"
            for kw_name in kw_names
            if kw_name not in allowed
        )
    return errors


def _validate_block(source: str, label: str) -> list[str]:
    tree = ast.parse(source, filename=label)
    imported, errors = _collect_honua_imports(tree, label)
    errors.extend(_check_async_connect_usage(tree, label))
    var_types = _track_bindings(tree, imported)
    errors.extend(_check_call_keywords(tree, (imported, var_types), label))
    return errors


@pytest.mark.parametrize("doc_path", FRONT_DOOR_DOCS, ids=lambda p: p.relative_to(ROOT).as_posix())
def test_front_door_doc_snippets_have_valid_imports_and_signatures(doc_path: Path) -> None:
    blocks = _extract_python_blocks(doc_path)
    assert blocks, f"Expected at least one Python snippet in {doc_path.name}"

    failures: list[str] = []
    rel = doc_path.relative_to(ROOT).as_posix()
    for line_no, code in blocks:
        failures.extend(_validate_block(code, f"{rel}:{line_no}"))

    assert not failures, "Front-door doc snippet drift detected:\n" + "\n".join(failures)


def test_doc_snippet_validator_catches_retired_kwargs_and_broken_imports() -> None:
    bad_import = "from honua_sdk import HonuaPortalClient\n"
    assert any("HonuaPortalClient" in err for err in _validate_block(bad_import, "synthetic:1"))

    bad_async = (
        "from honua_sdk import async_connect\n"
        "async def f():\n"
        "    async with await async_connect('https://demo.honua.io') as c:\n"
        "        pass\n"
    )
    assert any("async_connect" in err for err in _validate_block(bad_async, "synthetic:2"))

    bad_query_kwarg = (
        "from honua_sdk import connect\n"
        "with connect('https://demo.honua.io') as client:\n"
        "    zoning = client.layer('maui-zoning', 2)\n"
        "    zoning.query(where='1=1', out_fields=['*'])\n"
    )
    assert any("out_fields" in err for err in _validate_block(bad_query_kwarg, "synthetic:3"))

    bad_grpc_kwarg = (
        "from honua_sdk.grpc import QueryFeaturesRequest\n"
        "QueryFeaturesRequest(service_id='s', layer_id=0, return_geometry=True, result_record_count=10)\n"
    )
    grpc_errors = _validate_block(bad_grpc_kwarg, "synthetic:4")
    assert any("return_geometry" in err for err in grpc_errors)
    assert any("result_record_count" in err for err in grpc_errors)
