"""Intra-file sync/async twin code generation helpers for scripts/gen_sync.py."""

from __future__ import annotations

import ast
import difflib
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
_SDK_ROOT = ROOT / "packages/honua-sdk/honua_sdk"
_ADMIN_ROOT = ROOT / "packages/honua-admin/honua_admin"

_FOR_HEADER_RE = re.compile(r"^([ \t]+)for ([A-Za-z_]\w*) in (.+)$")
_RETURN_COMP_START_RE = re.compile(r"^([ \t]+)return \[$")
_COMP_VAR_RE = re.compile(r"^[ \t]+([A-Za-z_]\w*)$")
_COMP_FOR_RE = re.compile(r"^[ \t]+for ([A-Za-z_]\w*) in (.+)$")


@dataclass(frozen=True)
class GeneratedTwin:
    """An intra-file sync class generated directly from its ``Async*`` twin in the same module.

    The module delineates the generated sync class with::

        # gen_sync: begin <sync_class> from <async_class>
        ...
        # gen_sync: end <sync_class>
    """

    source: Path
    async_class: str
    sync_class: str

    @property
    def source_rel(self) -> str:
        return self.source.relative_to(ROOT).as_posix()


GENERATED_TWINS: tuple[GeneratedTwin, ...] = (
    GeneratedTwin(_SDK_ROOT / "protocols/_odata_crud.py", "_AsyncODataCrudMixin", "_SyncODataCrudMixin"),
    GeneratedTwin(_SDK_ROOT / "ogc.py", "AsyncHonuaOgcFeatures", "HonuaOgcFeatures"),
    GeneratedTwin(_SDK_ROOT / "ogc.py", "AsyncHonuaOgcFeatureCollection", "HonuaOgcFeatureCollection"),
    GeneratedTwin(_SDK_ROOT / "protocols/odata.py", "AsyncODataClient", "ODataClient"),
    GeneratedTwin(_SDK_ROOT / "protocols/ogc_styles.py", "AsyncOgcStylesClient", "OgcStylesClient"),
    GeneratedTwin(_SDK_ROOT / "protocols/terrain.py", "AsyncTerrainClient", "TerrainClient"),
    GeneratedTwin(_SDK_ROOT / "protocols/vector_tiles.py", "AsyncVectorTileServerClient", "VectorTileServerClient"),
    GeneratedTwin(_SDK_ROOT / "protocols/routing.py", "AsyncRoutingClient", "RoutingClient"),
    GeneratedTwin(_SDK_ROOT / "protocols/temporal.py", "AsyncHonuaTemporalClient", "HonuaTemporalClient"),
    GeneratedTwin(_SDK_ROOT / "protocols/static_map.py", "AsyncStaticMapClient", "StaticMapClient"),
    GeneratedTwin(_SDK_ROOT / "protocols/version_management.py", "AsyncVersionManagementClient", "VersionManagementClient"),
    GeneratedTwin(_SDK_ROOT / "protocols/replica_sync.py", "AsyncReplicaSyncClient", "ReplicaSyncClient"),
    GeneratedTwin(_ADMIN_ROOT / "webhooks.py", "AsyncWebhookChannelsClient", "WebhookChannelsClient"),
    GeneratedTwin(_ADMIN_ROOT / "schedules.py", "AsyncSchedulesClient", "SchedulesClient"),
)


def _find_class_node(tree: ast.Module, name: str) -> ast.ClassDef:
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == name:
            return node
    raise KeyError(name)


def _collapse_multiline_for_yield(text: str) -> str:
    """Collapse multi-line ``for var in (<call>):\\n    yield var`` into ``yield from <call>`` in O(N)."""
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    idx = 0
    total = len(lines)
    while idx < total:
        match = _FOR_HEADER_RE.match(lines[idx].rstrip("\r\n"))
        if match and not lines[idx].rstrip().endswith(":"):
            indent, var_name, head_expr = match.groups()
            scan = idx + 1
            while scan < total and not lines[scan].rstrip().endswith(":"):
                scan += 1
            if scan + 1 < total and lines[scan + 1].rstrip("\r\n") == f"{indent}    yield {var_name}":
                closing = lines[scan].rstrip("\r\n")[:-1] + "\n"
                out.append(f"{indent}yield from {head_expr}\n")
                out.extend(lines[idx + 1 : scan])
                out.append(closing)
                idx = scan + 2
                continue
        out.append(lines[idx])
        idx += 1
    return "".join(out)


def _collapse_identity_list_comp(text: str) -> str:
    """Collapse ``return [\\n    x\\n    for x in <call>\\n]`` into ``return list(\\n    <call>\\n)``."""
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    idx = 0
    total = len(lines)
    while idx < total:
        m_start = _RETURN_COMP_START_RE.match(lines[idx].rstrip("\r\n"))
        if m_start and idx + 2 < total:
            indent = m_start.group(1)
            m_var = _COMP_VAR_RE.match(lines[idx + 1].rstrip("\r\n"))
            m_for = _COMP_FOR_RE.match(lines[idx + 2].rstrip("\r\n"))
            if m_var and m_for and m_var.group(1) == m_for.group(1):
                scan = idx + 3
                while scan < total and lines[scan].rstrip("\r\n") != f"{indent}]":
                    scan += 1
                if scan < total:
                    out.append(f"{indent}return list(\n")
                    out.append(f"{indent}    {m_for.group(2)}\n")
                    out.extend(lines[idx + 3 : scan])
                    out.append(f"{indent})\n")
                    idx = scan + 1
                    continue
        out.append(lines[idx])
        idx += 1
    return "".join(out)


@dataclass(frozen=True)
class TwinGeneratorContext:
    rules: tuple[Any, ...]
    async_only_re: re.Pattern[str]


def generate_twin_file(
    source_text: str,
    twins: tuple[GeneratedTwin, ...],
    ctx: TwinGeneratorContext,
) -> str:
    """Regenerate every ``GeneratedTwin`` marker block inside *source_text*."""
    tree = ast.parse(source_text)
    lines = source_text.splitlines(keepends=True)
    updated = source_text
    for twin in twins:
        async_node = _find_class_node(tree, twin.async_class)
        start_line = min([async_node.lineno, *(dec.lineno for dec in async_node.decorator_list)])
        end_line = async_node.end_lineno
        if end_line is None:
            raise ValueError(f"{twin.source_rel}: unable to determine end line of {twin.async_class}")
        rendered = ctx.async_only_re.sub("", "".join(lines[start_line - 1 : end_line]))
        for rule in ctx.rules:
            rendered = rule.apply(rendered)
        rendered = _collapse_multiline_for_yield(rendered)
        rendered = _collapse_identity_list_comp(rendered)
        if not rendered.endswith("\n"):
            rendered += "\n"
        begin_marker = f"# gen_sync: begin {twin.sync_class} from {twin.async_class}\n"
        end_marker = f"# gen_sync: end {twin.sync_class}\n"
        banner = f"# AUTO-GENERATED from {twin.async_class} by scripts/gen_sync.py — do not edit by hand.\n"
        pattern = re.compile(re.escape(begin_marker) + r".*?" + re.escape(end_marker), re.DOTALL)
        if not pattern.search(updated):
            raise ValueError(
                f"{twin.source_rel}: missing markers {begin_marker.strip()!r} .. {end_marker.strip()!r}"
            )
        replacement = f"{begin_marker}{banner}{rendered}{end_marker}"
        updated = pattern.sub(lambda _m, rep=replacement: rep, updated, count=1)
    return updated


def grouped_generated_twins() -> list[tuple[Path, tuple[GeneratedTwin, ...]]]:
    grouped: dict[Path, list[GeneratedTwin]] = {}
    for twin in GENERATED_TWINS:
        grouped.setdefault(twin.source, []).append(twin)
    return [(path, tuple(items)) for path, items in grouped.items()]


def write_generated_twins(ctx: TwinGeneratorContext) -> None:
    for path, twins in grouped_generated_twins():
        current = path.read_text(encoding="utf-8")
        regenerated = generate_twin_file(current, twins, ctx)
        path.write_text(regenerated, encoding="utf-8")
        names = ", ".join(t.sync_class for t in twins)
        print(f"updated {path.relative_to(ROOT).as_posix()} ({names})")


def check_generated_twins(ctx: TwinGeneratorContext) -> list[str]:
    stale: list[str] = []
    for path, twins in grouped_generated_twins():
        rel = path.relative_to(ROOT).as_posix()
        current = path.read_text(encoding="utf-8")
        regenerated = generate_twin_file(current, twins, ctx)
        if regenerated != current:
            stale.append(rel)
            diff = difflib.unified_diff(
                current.splitlines(keepends=True),
                regenerated.splitlines(keepends=True),
                fromfile=f"{rel} (committed)",
                tofile=f"{rel} (regenerated)",
            )
            sys.stderr.writelines(diff)
    return stale
