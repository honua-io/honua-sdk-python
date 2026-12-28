"""Tests for named record replacements and consolidated cursor error wrapping."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import httpx
import pytest

pytest.importorskip("honua_gp")
from honua_admin._export_models import (
    ExportStreamMetadata,
    StreamRequestConfig,
    StreamTarget,
    build_same_origin_stream_kwargs,
)
from honua_admin._export_sink import ExportStreamSink
from honua_gp._errors import ExecuteError, HonuaGpConfigurationError
from honua_gp._projector_helpers import CallArgs, bind_named_args
from honua_gp.da import _wrap_da_errors

ROOT = Path(__file__).resolve().parents[1]


def _heterogeneous_tuple_params(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for arg in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs):
                ann = arg.annotation
                if isinstance(ann, ast.Subscript) and isinstance(ann.value, ast.Name) and ann.value.id == "tuple":
                    if isinstance(ann.slice, ast.Tuple) and not any(
                        isinstance(elt, ast.Constant) and elt.value is Ellipsis for elt in ann.slice.elts
                    ):
                        found.append(f"{path.name}:{node.name}({arg.arg})")
    return found


def test_target_modules_avoid_heterogeneous_tuple_parameters() -> None:
    paths = (
        ROOT / "packages" / "honua-admin" / "honua_admin" / "_export_models.py",
        ROOT / "packages" / "honua-admin" / "honua_admin" / "_export_sink.py",
        ROOT / "packages" / "honua-admin" / "honua_admin" / "_subclient_layers.py",
        ROOT / "packages" / "honua-gp" / "honua_gp" / "_projector_helpers.py",
    )
    violations = [item for path in paths for item in _heterogeneous_tuple_params(path)]
    assert violations == []


def test_da_module_uses_single_error_wrapping_context_manager() -> None:
    source = (ROOT / "packages" / "honua-gp" / "honua_gp" / "da" / "__init__.py").read_text(encoding="utf-8")
    assert source.count("except (ExecuteError, HonuaGpConfigurationError, HonuaGpResolveError") == 1


def test_export_stream_metadata_and_request_config_records() -> None:
    meta = ExportStreamMetadata(download_url="https://example.test/out.gpkg")
    target = StreamTarget(metadata=meta)
    assert target.metadata.download_url == "https://example.test/out.gpkg"

    sink = ExportStreamSink(None, 1024)
    sink.write(b"abc")
    result = sink.build_result({"content-type": "application/octet-stream"}, target.metadata)
    assert result.download_url == "https://example.test/out.gpkg"
    assert result.content == b"abc"

    class _Client:
        _timeout = 12.0

    kwargs = build_same_origin_stream_kwargs(
        httpx.URL("https://example.test/export"),
        {"format": "gpkg"},
        StreamRequestConfig(options=None, client=_Client()),
    )
    assert kwargs["method"] == "GET"
    assert kwargs["params"] == {"format": "gpkg"}


def test_bind_named_args_accepts_call_args_record() -> None:
    bound = bind_named_args("tool", ("a", "b"), CallArgs(("x",), {"b": 2}))
    assert bound == {"a": "x", "b": 2}


def test_wrap_da_errors_preserves_cause_and_typed_errors() -> None:
    boom = RuntimeError("network reset")
    with pytest.raises(ExecuteError) as exc_info:
        with _wrap_da_errors("da.SearchCursor"):
            raise boom
    assert exc_info.value.__cause__ is boom

    cfg = HonuaGpConfigurationError("bad field")
    with pytest.raises(HonuaGpConfigurationError) as cfg_info:
        with _wrap_da_errors("da.SearchCursor"):
            raise cfg
    assert cfg_info.value is cfg

    stop: Any = StopIteration()
    with pytest.raises(StopIteration):
        with _wrap_da_errors("da.SearchCursor"):
            raise stop
