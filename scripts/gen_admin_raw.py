#!/usr/bin/env python3
"""Generate ``honua_admin.raw.generated.operations`` from the pinned Admin OpenAPI spec.

Reads ``compatibility/admin-client.v1.json`` (the same pinned ``admin-api.json``
contract as ``honua-sdk-js``), verifies its SHA-256 digest and operation count,
and writes the typed operation catalog consumed by ``honua_admin.raw``.

Usage::

    python scripts/gen_admin_raw.py          # regenerate the committed catalog
    python scripts/gen_admin_raw.py --check  # fail if the committed catalog drifted
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import re
import sys
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST_PATH = ROOT / "compatibility" / "admin-client.v1.json"
DEFAULT_OUTPUT_PATH = ROOT / "packages" / "honua-admin" / "honua_admin" / "raw" / "generated" / "operations.py"
MIN_OPERATION_COUNT = 396
HTTP_METHODS = frozenset({"delete", "get", "head", "options", "patch", "post", "put", "trace"})
HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
SUCCESS_STATUS_RE = re.compile(r"^(?:2\d\d|2XX)$")


@dataclass(frozen=True)
class SourceManifest:
    server_repository: str
    server_sha: str
    spec_path: str
    spec_sha256: str
    operation_count: int
    admin_base_path: str

    @property
    def raw_url(self) -> str:
        return f"https://raw.githubusercontent.com/{self.server_repository}/{self.server_sha}/{self.spec_path}"


@dataclass(frozen=True)
class CollectedOperation:
    operation_id: str
    method: str
    path: str
    summary: str
    tags: tuple[str, ...]
    mutating: bool
    request_content_types: tuple[str, ...]
    response_content_types: tuple[str, ...]


def _normalize_lf(text: str) -> str:
    return text.replace("\r\n", "\n")


def _require_non_empty_str(data: Mapping[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Admin client source manifest is missing {key}.")
    return value


def load_source_manifest(path: Path = DEFAULT_MANIFEST_PATH) -> SourceManifest:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, Mapping):
        raise ValueError("Admin client source manifest must be a JSON object.")
    server_sha = _require_non_empty_str(data, "serverSha")
    spec_sha256 = _require_non_empty_str(data, "specSha256")
    if not HEX40_RE.match(server_sha):
        raise ValueError("Admin client source manifest serverSha must be a 40-char hex SHA.")
    if not HEX64_RE.match(spec_sha256):
        raise ValueError("Admin client source manifest specSha256 must be a 64-char hex SHA-256.")
    count = data.get("operationCount")
    if type(count) is not int or count < MIN_OPERATION_COUNT:
        raise ValueError(f"Admin client source manifest requires operationCount >= {MIN_OPERATION_COUNT}.")
    return SourceManifest(
        server_repository=_require_non_empty_str(data, "serverRepository"),
        server_sha=server_sha,
        spec_path=_require_non_empty_str(data, "specPath"),
        spec_sha256=spec_sha256,
        operation_count=count,
        admin_base_path=_require_non_empty_str(data, "adminBasePath"),
    )


def load_spec_text(manifest: SourceManifest, *, spec_path: Path | None = None) -> str:
    local_override = spec_path or (
        Path(env_path) if (env_path := os.environ.get("HONUA_ADMIN_OPENAPI_PATH")) else None
    )
    if local_override is not None:
        raw = _normalize_lf(local_override.read_text(encoding="utf-8"))
    else:
        url = os.environ.get("HONUA_ADMIN_OPENAPI_URL") or manifest.raw_url
        if not url.startswith("https://"):
            raise ValueError(f"Admin OpenAPI URL must use https://: {url!r}")
        request = urllib.request.Request(  # noqa: S310 -- https scheme enforced above
            url,
            headers={"Accept": "application/json", "User-Agent": "honua-sdk-python-admin-raw-generator"},
        )
        with urllib.request.urlopen(request, timeout=30.0) as response:  # noqa: S310 -- https scheme enforced above
            raw = _normalize_lf(response.read().decode("utf-8"))
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    if digest != manifest.spec_sha256:
        raise ValueError(
            f"Pinned admin OpenAPI digest mismatch: expected {manifest.spec_sha256}, received {digest}. "
            "Advance compatibility/admin-client.v1.json deliberately; never generate from an unreviewed contract."
        )
    return raw


def _response_content_types(responses: Mapping[str, Any]) -> tuple[str, ...]:
    types: set[str] = set()
    for status, response in responses.items():
        if not SUCCESS_STATUS_RE.match(str(status)) or not isinstance(response, Mapping):
            continue
        content = response.get("content")
        if isinstance(content, Mapping):
            types.update(str(ct) for ct in content)
    return tuple(sorted(types))


def collect_operations(document: Mapping[str, Any]) -> list[CollectedOperation]:
    paths = document.get("paths")
    if not isinstance(paths, Mapping):
        raise ValueError("Admin OpenAPI document has no paths object.")
    seen: set[str] = set()
    operations: list[CollectedOperation] = []
    for route in sorted(paths):
        path_item = paths[route]
        if not isinstance(path_item, Mapping):
            continue
        for method in sorted(path_item):
            if method not in HTTP_METHODS:
                continue
            op = path_item[method]
            if not isinstance(op, Mapping) or not isinstance(op.get("operationId"), str) or not op["operationId"]:
                raise ValueError(f"{method.upper()} {route} has no operationId.")
            op_id = op["operationId"]
            if op_id in seen:
                raise ValueError(f"Duplicate operationId {op_id}.")
            seen.add(op_id)
            req_content = (op.get("requestBody") or {}).get("content") if isinstance(op.get("requestBody"), Mapping) else {}
            req_types = tuple(sorted(str(ct) for ct in req_content)) if isinstance(req_content, Mapping) else ()
            raw_tags = op.get("tags")
            tags = tuple(str(t) for t in raw_tags) if isinstance(raw_tags, list) else ()
            upper_method = method.upper()
            operations.append(
                CollectedOperation(
                    operation_id=op_id,
                    method=upper_method,
                    path=str(route),
                    summary=str(op.get("summary") or op_id),
                    tags=tags,
                    mutating=upper_method not in {"GET", "HEAD", "OPTIONS"},
                    request_content_types=req_types,
                    response_content_types=_response_content_types(op.get("responses") or {}),
                )
            )
    operations.sort(key=lambda item: item.operation_id)
    return operations


def _render_tuple_field(field_name: str, values: Sequence[str]) -> list[str]:
    if not values:
        return [f"            {field_name}=(),"]
    single = f"({values[0]!r},)" if len(values) == 1 else "(" + ", ".join(repr(value) for value in values) + ")"
    line = f"            {field_name}={single},"
    if len(line) <= 120:
        return [line]
    return [
        f"            {field_name}=(",
        *(f"                {value!r}," for value in values),
        "            ),",
    ]


def _render_entry(op: CollectedOperation) -> list[str]:
    return [
        f"        {op.operation_id!r}: AdminOperationDescriptor(",
        f"            operation_id={op.operation_id!r},",
        f"            method={op.method!r},",
        f"            path={op.path!r},",
        f"            summary={op.summary!r},",
        *_render_tuple_field("tags", op.tags),
        f"            mutating={op.mutating!r},",
        *_render_tuple_field("request_content_types", op.request_content_types),
        *_render_tuple_field("response_content_types", op.response_content_types),
        "        ),",
    ]


def _render_header(manifest: SourceManifest, count: int) -> list[str]:
    return [
        '"""Generated Admin REST OpenAPI operation catalog."""',
        "# AUTO-GENERATED from compatibility/admin-client.v1.json by scripts/gen_admin_raw.py — do not edit by hand.",
        f"# Source: {manifest.server_repository}@{manifest.server_sha}/{manifest.spec_path}",
        f"# SHA-256: {manifest.spec_sha256}; operations: {count}",
        "# Regenerate with: python scripts/gen_admin_raw.py",
        "",
        "from __future__ import annotations",
        "",
        "from collections.abc import Mapping",
        "from dataclasses import dataclass",
        "from types import MappingProxyType",
        "from typing import Literal, TypeAlias",
        "",
        f"ADMIN_API_OPERATION_COUNT: int = {count}",
        f"ADMIN_API_SERVER_SHA: str = {manifest.server_sha!r}",
        f"ADMIN_API_SPEC_SHA256: str = {manifest.spec_sha256!r}",
        f"ADMIN_API_BASE_PATH: str = {manifest.admin_base_path!r}",
        "",
    ]


def _render_descriptor_class() -> list[str]:
    return [
        "@dataclass(frozen=True, slots=True)",
        "class AdminOperationDescriptor:",
        '    """Static OpenAPI metadata for one Honua Admin REST operation."""',
        "",
        "    operation_id: str",
        "    method: str",
        "    path: str",
        "    summary: str",
        "    tags: tuple[str, ...]",
        "    mutating: bool",
        "    request_content_types: tuple[str, ...]",
        "    response_content_types: tuple[str, ...]",
        "",
        "",
    ]


def _render_exports() -> list[str]:
    return [
        "__all__ = [",
        '    "ADMIN_API_BASE_PATH",',
        '    "ADMIN_API_OPERATION_COUNT",',
        '    "ADMIN_API_SERVER_SHA",',
        '    "ADMIN_API_SPEC_SHA256",',
        '    "ADMIN_OPERATIONS",',
        '    "AdminOperationDescriptor",',
        '    "AdminOperationId",',
        "]",
        "",
    ]


def render_operations_module(manifest: SourceManifest, operations: Sequence[CollectedOperation]) -> str:
    if len(operations) != manifest.operation_count:
        raise ValueError(
            f"Pinned admin OpenAPI operation count mismatch: expected {manifest.operation_count}, "
            f"received {len(operations)}."
        )
    lines = _render_header(manifest, len(operations))
    lines.append("AdminOperationId: TypeAlias = Literal[")
    lines.extend(f"    {op.operation_id!r}," for op in operations)
    lines.extend(["]", "", ""])
    lines.extend(_render_descriptor_class())
    lines.extend([
        "ADMIN_OPERATIONS: Mapping[AdminOperationId, AdminOperationDescriptor] = MappingProxyType(",
        "    {",
    ])
    for op in operations:
        lines.extend(_render_entry(op))
    lines.extend(["    }", ")", ""])
    lines.extend(_render_exports())
    return "\n".join(lines)


def generate_catalog(*, manifest_path: Path = DEFAULT_MANIFEST_PATH, spec_path: Path | None = None) -> str:
    manifest = load_source_manifest(manifest_path)
    document = json.loads(load_spec_text(manifest, spec_path=spec_path))
    operations = collect_operations(document)
    return render_operations_module(manifest, operations)


def check_catalog(expected: str, output_path: Path = DEFAULT_OUTPUT_PATH) -> int:
    try:
        actual = _normalize_lf(output_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        sys.stderr.write(f"Generated admin raw catalog is missing: {output_path}\n")
        return 1
    if actual == expected:
        display = output_path.relative_to(ROOT) if output_path.is_relative_to(ROOT) else output_path
        print(f"Generated admin raw catalog is current ({display}).")
        return 0
    diff = difflib.unified_diff(
        actual.splitlines(keepends=True),
        expected.splitlines(keepends=True),
        fromfile=f"{output_path} (committed)",
        tofile=f"{output_path} (regenerated)",
    )
    sys.stderr.writelines(diff)
    sys.stderr.write("\nRun `python scripts/gen_admin_raw.py` and commit the result.\n")
    return 1


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Fail if the committed catalog differs from regeneration.")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST_PATH, help="Source pin manifest path.")
    parser.add_argument("--spec", type=Path, default=None, help="Local OpenAPI JSON file (offline override).")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH, help="Output Python module path.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    rendered = generate_catalog(manifest_path=args.manifest, spec_path=args.spec)
    if args.check:
        return check_catalog(rendered, output_path=args.output)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(rendered, encoding="utf-8")
    print(f"Wrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
