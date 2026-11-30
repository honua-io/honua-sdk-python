"""Reusable offline and registry validation checks for agent skills."""

from __future__ import annotations

import ast
import http.client
import json
import re
import shlex
import tomllib
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from _frontmatter import parse_skill_frontmatter

PACKAGE_PATHS: dict[str, tuple[str, str]] = {
    "honua-sdk": ("packages/honua-sdk", "packages/honua-sdk/pyproject.toml"),
    "honua-admin": ("packages/honua-admin", "packages/honua-admin/pyproject.toml"),
    "honua-gp": ("packages/honua-gp", "packages/honua-gp/pyproject.toml"),
}
PACKAGE_SOURCE_DIRS: dict[str, str] = {
    "honua_sdk": "packages/honua-sdk/honua_sdk",
    "honua_admin": "packages/honua-admin/honua_admin",
}

PLACEHOLDER_GUARD = (
    r"(?!<|\$\{|env:|\[|\*|REDACTED|redacted|your-|YOUR-|xxx|XXX"
    r"|change-?me|placeholder|example|secret\b|token\b)"
)

CREDENTIAL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("PEM private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("AWS access key id", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("provider API key", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")),
    ("JSON web token", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
    ("inline bearer token", re.compile(r"\bBearer\s+(?!<|\$\{)[A-Za-z0-9._~+/=-]{16,}")),
    (
        "assigned secret literal",
        re.compile(
            r"\b(?:password|passwd|pwd|secret|api[_-]?key|apikey|access[_-]?token"
            r"|client[_-]?secret|connection[_-]?string|private[_-]?key)\b"
            rf"\s*[:=]\s*[\"']?{PLACEHOLDER_GUARD}[A-Za-z0-9._~+/=-]{{8,}}",
            re.IGNORECASE,
        ),
    ),
    (
        "long opaque literal",
        re.compile(r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{40,}={0,2}(?![A-Za-z0-9+/=])"),
    ),
)

REPO_PATH_RE = re.compile(
    r"(?:^|[\s`(\"'])((?:\.github|compatibility|conformance|docs|examples|packages|release|scripts|skills|tests)"
    r"/[A-Za-z0-9._/-]+\.(?:py|json|md|txt|yml|yaml|toml|sh))"
)
ROOT_FILE_RE = re.compile(
    r"\b(README\.md|INSTALL\.md|pyproject\.toml|\.release-please-manifest\.json|mkdocs\.yml|CHANGELOG\.md)\b"
)
RAW_HTTP_RE = re.compile(
    r"\b(?:curl(?:\.exe)?|wget(?:\.exe)?|Invoke-WebRequest|Invoke-RestMethod)\b",
    re.IGNORECASE,
)
PRIVATE_IMPORT_RE = re.compile(r"\b(?:honua_sdk|honua_admin)(?:\.[A-Za-z0-9_]+)*\._[A-Za-z0-9_]+")
SOURCE_PATH_IMPORT_RE = re.compile(r"\bpackages/honua-(?:sdk|admin)/honua_(?:sdk|admin)/")
PYTHON_FENCE_RE = re.compile(r"```(?:python|py)\b[^\n]*\n(.*?)```", re.DOTALL)
FROM_IMPORT_RE = re.compile(r"^\s*from\s+(honua_(?:sdk|admin)(?:\.[A-Za-z0-9_]+)*)\s+import\s+([^\n#]+)", re.MULTILINE)
PINNED_PKG_RE = re.compile(
    r"(?<![\w.-])(honua-sdk|honua-admin|honua-gp)(?:\[[A-Za-z0-9_,-]+\])?==(\d+\.\d+\.\d+(?:[a-zA-Z0-9.-]*)?)"
)
PIP_INSTALL_RE = re.compile(r"\bpip\s+install\b([^\n;]+)")
HONUA_REQ_TOKEN_RE = re.compile(r"^(honua-sdk|honua-admin|honua-gp)(?:\[[A-Za-z0-9_,-]+\])?(.*)$")
EXACT_PIN_TAIL_RE = re.compile(r"^==(\d+\.\d+\.\d+(?:[A-Za-z0-9.-]*)?)$")
RECEIPT_SUFFIXES = (".tar.gz", ".tgz", ".zip")
RECEIPT_NAME_MARKERS = ("manifest.sha256", "transcript")


@dataclass(frozen=True)
class SkillContext:
    """Context for validating a markdown document inside the repository."""

    root: Path
    rel_file: str
    body: str


def parse_frontmatter(source: str, rel_file: str) -> tuple[dict[str, str | list[str]] | None, str, list[str]]:
    """Parse YAML frontmatter from a SKILL.md file via the shared parser."""
    fields, body, error = parse_skill_frontmatter(source)
    if error is not None:
        return None, "", [f"{rel_file}: {error}"]
    return fields, body, []


def load_package_versions(root: Path) -> tuple[dict[str, str], list[str]]:
    """Load canonical package versions from release-please manifest and pyproject.toml."""
    errors: list[str] = []
    manifest_path = root / ".release-please-manifest.json"
    if not manifest_path.is_file():
        return {}, [".release-please-manifest.json: file not found"]
    manifest: dict[str, str] = json.loads(manifest_path.read_text(encoding="utf-8"))
    versions: dict[str, str] = {}
    for pkg_name, (manifest_key, pyproject_rel) in PACKAGE_PATHS.items():
        manifest_ver = manifest.get(manifest_key)
        pyproject_path = root / pyproject_rel
        if not pyproject_path.is_file():
            errors.append(f"{pyproject_rel}: file not found")
            continue
        data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
        pyproject_ver = data.get("project", {}).get("version")
        if manifest_ver != pyproject_ver:
            errors.append(
                f"{pyproject_rel}: version {pyproject_ver!r} disagrees with "
                f".release-please-manifest.json {manifest_ver!r}"
            )
        if isinstance(manifest_ver, str):
            versions[pkg_name] = manifest_ver
    return versions, errors


def load_public_api_exports(root: Path) -> dict[str, set[str]]:
    """Load top-level public API exports from compatibility/public-api.json."""
    snapshot_path = root / "compatibility" / "public-api.json"
    if not snapshot_path.is_file():
        return {}
    data = json.loads(snapshot_path.read_text(encoding="utf-8"))
    modules = data.get("modules", {})
    return {
        mod_name: set(mod_info.get("exports", ()))
        for mod_name, mod_info in modules.items()
        if isinstance(mod_info, dict)
    }


def check_no_credentials(body: str, rel_file: str) -> list[str]:
    """Reject credential-shaped literals in skill or catalog content."""
    errors: list[str] = []
    for label, pattern in CREDENTIAL_PATTERNS:
        for match in pattern.finditer(body):
            excerpt = match.group(0)[:24]
            errors.append(
                f'{rel_file}: possible {label} ("{excerpt}...") — reference env vars or placeholders, never embed secrets'
            )
    return errors


def check_references(ctx: SkillContext) -> list[str]:
    """Verify repo-relative paths exist and reject raw HTTP commands."""
    errors: list[str] = []
    for rel in sorted({match.group(1) for match in REPO_PATH_RE.finditer(ctx.body)}):
        if not (ctx.root / rel).exists():
            errors.append(f'{ctx.rel_file}: references file "{rel}" that does not exist')
    for name in sorted({match.group(1) for match in ROOT_FILE_RE.finditer(ctx.body)}):
        if not (ctx.root / name).exists():
            errors.append(f'{ctx.rel_file}: references root file "{name}" that does not exist')
    for match in RAW_HTTP_RE.finditer(ctx.body):
        errors.append(f"{ctx.rel_file}: uses raw HTTP command '{match.group(0)}'; use the public Python SDK instead")
    return errors


def _extract_python_imports(code: str) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    try:
        tree = ast.parse(code)
    except SyntaxError:
        for match in FROM_IMPORT_RE.finditer(code):
            mod = match.group(1)
            for item in match.group(2).strip("() ").split(","):
                name = item.strip().split(" as ")[0].strip()
                if name and name != "*":
                    pairs.append((mod, name))
        return pairs
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                pairs.append((node.module, alias.name))
    return pairs


def _module_source_path(root: Path, module: str) -> Path | None:
    parts = module.split(".")
    base_rel = PACKAGE_SOURCE_DIRS.get(parts[0])
    if base_rel is None or any(part.startswith("_") for part in parts[1:]):
        return None
    target = root.joinpath(base_rel, *parts[1:])
    if target.with_suffix(".py").is_file():
        return target.with_suffix(".py")
    if (target / "__init__.py").is_file():
        return target / "__init__.py"
    return None


def _extract_module_public_symbols(source_path: Path) -> set[str]:
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "__all__" and isinstance(node.value, (ast.List, ast.Tuple)):
                    return {elt.value for elt in node.value.elts if isinstance(elt, ast.Constant) and isinstance(elt.value, str)}
    symbols: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
            symbols.add(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and not target.id.startswith("_"):
                    symbols.add(target.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and not node.target.id.startswith("_"):
            symbols.add(node.target.id)
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                name = alias.asname or alias.name
                if name != "*" and not name.startswith("_"):
                    symbols.add(name)
    return symbols


def _resolve_allowed_exports(root: Path, module: str, public_exports: dict[str, set[str]]) -> set[str] | None:
    if module in public_exports:
        return public_exports[module]
    source_path = _module_source_path(root, module)
    if source_path is None:
        return None
    return _extract_module_public_symbols(source_path)


def check_public_api_surface(ctx: SkillContext, public_exports: dict[str, set[str]]) -> list[str]:
    """Ensure skills only use documented public honua_sdk / honua_admin entry points."""
    errors: list[str] = []
    for match in PRIVATE_IMPORT_RE.finditer(ctx.body):
        errors.append(f"{ctx.rel_file}: references private internal path '{match.group(0)}'")
    for match in SOURCE_PATH_IMPORT_RE.finditer(ctx.body):
        errors.append(f"{ctx.rel_file}: references source checkout path '{match.group(0)}'; use installed package")
    cache: dict[str, set[str] | None] = {}
    for block in PYTHON_FENCE_RE.findall(ctx.body):
        for module, symbol in _extract_python_imports(block):
            if not module.startswith(("honua_sdk", "honua_admin")):
                continue
            if symbol.startswith("_") and symbol != "__version__":
                errors.append(f"{ctx.rel_file}: imports private symbol '{symbol}' from '{module}'")
                continue
            if module not in cache:
                cache[module] = _resolve_allowed_exports(ctx.root, module, public_exports)
            allowed = cache[module]
            if allowed is None:
                errors.append(f"{ctx.rel_file}: imports from unknown public module '{module}'")
            elif symbol != "*" and symbol not in allowed:
                errors.append(f"{ctx.rel_file}: imports '{symbol}' from '{module}', which is not a public export")
    return errors


def _tokenize_pip_args(raw: str) -> list[str]:
    try:
        return shlex.split(raw)
    except ValueError:
        return [tok.strip("\"'") for tok in raw.split()]


def check_package_versions(ctx: SkillContext, versions: dict[str, str]) -> tuple[set[tuple[str, str]], list[str]]:
    """Verify every pinned SDK version matches the repo manifest and reject non-exact installs."""
    errors: list[str] = []
    pins: set[tuple[str, str]] = set()
    for match in PINNED_PKG_RE.finditer(ctx.body):
        pkg, version = match.group(1), match.group(2)
        expected = versions.get(pkg)
        if expected is None:
            errors.append(f"{ctx.rel_file}: pins unknown package '{pkg}=={version}'")
        elif version != expected:
            errors.append(f"{ctx.rel_file}: pins {pkg}=={version} but repository publishes {expected}")
        else:
            pins.add((pkg, version))
    for install_match in PIP_INSTALL_RE.finditer(ctx.body):
        for token in _tokenize_pip_args(install_match.group(1)):
            req_match = HONUA_REQ_TOKEN_RE.match(token)
            if not req_match:
                continue
            pkg, tail = req_match.group(1), req_match.group(2)
            expected = versions.get(pkg, "<version>")
            if not EXACT_PIN_TAIL_RE.match(tail):
                errors.append(f"{ctx.rel_file}: non-exact pip install '{token}'; pin '{pkg}=={expected}'")
    return pins, errors


def check_no_committed_receipts(skills_dir: Path, root: Path) -> list[str]:
    """Reject receipt archives or raw transcripts committed under skills/."""
    errors: list[str] = []
    for path in sorted(skills_dir.rglob("*")):
        if not path.is_file():
            continue
        lower = path.name.lower()
        if lower.endswith(RECEIPT_SUFFIXES) or any(marker in lower for marker in RECEIPT_NAME_MARKERS):
            rel = path.relative_to(root).as_posix()
            errors.append(f"{rel}: receipt artifacts belong in GitHub Release assets, not in the repository")
    return errors


def check_pypi_registry(pins: set[tuple[str, str]]) -> list[str]:
    """Opt-in live lane: confirm each pinned package version resolves on PyPI."""
    errors: list[str] = []
    for pkg, version in sorted(pins):
        path = f"/pypi/{quote(pkg, safe='')}/{quote(version, safe='')}/json"
        conn = http.client.HTTPSConnection("pypi.org", timeout=15)
        try:
            conn.request("GET", path, headers={"Accept": "application/json", "User-Agent": "honua-sdk-verify-skills"})
            resp = conn.getresponse()
            resp.read()
            if resp.status != 200:
                errors.append(f"registry lane: {pkg}=={version} not available on PyPI (HTTP {resp.status})")
        except OSError as exc:
            errors.append(f"registry lane: {pkg}=={version} lookup failed: {exc}")
        finally:
            conn.close()
    return errors
