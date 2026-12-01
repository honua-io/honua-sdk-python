"""Compatibility gate for server contracts and public SDK API drift."""

from __future__ import annotations

import argparse
import ast
import dataclasses
import difflib
import enum
import inspect
import json
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple

ROOT = Path(__file__).resolve().parents[1]
API_SNAPSHOT_PATH = ROOT / "compatibility" / "public-api.json"
MATRIX_PATH = ROOT / "compatibility" / "server-matrix.json"
PROTOCOL_FACTORY_SNAPSHOT_PATH = ROOT / "compatibility" / "protocol-factories.json"
PUBLIC_MODULES = ("honua_sdk", "honua_sdk.grpc", "honua_admin")
PROTOCOL_FACTORY_RETURN_SUFFIXES = ("Client", "Features")


def _add_source_paths() -> None:
    for path in (ROOT / "packages" / "honua-admin", ROOT / "packages" / "honua-sdk"):
        value = str(path)
        if value not in sys.path:
            sys.path.insert(0, value)


_add_source_paths()

from honua_admin import AdminCompatibilityBaseline  # noqa: E402
from honua_admin import evaluate_admin_compatibility  # noqa: E402
from honua_admin._models import AdminCompatibilityMetadata  # noqa: E402


def _json_dumps(data: Mapping[str, Any]) -> str:
    return json.dumps(data, indent=2, sort_keys=True) + "\n"


def _signature(value: Any) -> str | None:
    try:
        return str(inspect.signature(value))
    except (TypeError, ValueError):
        return None


def _annotation(value: Any) -> str:
    if isinstance(value, str):
        return value
    name = getattr(value, "__qualname__", None)
    module = getattr(value, "__module__", None)
    if name and module and module != "builtins":
        return f"{module}.{name}"
    if name:
        return name
    return repr(value)


def _field_default(field: dataclasses.Field[Any]) -> dict[str, str]:
    if field.default is not dataclasses.MISSING:
        return {"default": repr(field.default)}
    if field.default_factory is not dataclasses.MISSING:
        factory = field.default_factory
        factory_name = getattr(factory, "__qualname__", repr(factory))
        factory_module = getattr(factory, "__module__", None)
        if factory_module and factory_module != "builtins":
            factory_name = f"{factory_module}.{factory_name}"
        return {"defaultFactory": factory_name}
    return {}


def _collect_dataclass_fields(cls: type[Any]) -> list[dict[str, str]]:
    annotations = getattr(cls, "__annotations__", {})
    collected = []
    for field in dataclasses.fields(cls):
        item = {
            "name": field.name,
            "annotation": _annotation(annotations.get(field.name, field.type)),
        }
        item.update(_field_default(field))
        collected.append(item)
    return collected


def _collect_public_methods(cls: type[Any]) -> dict[str, dict[str, Any]]:
    methods: dict[str, dict[str, Any]] = {}
    for name, raw_value in sorted(cls.__dict__.items()):
        if name.startswith("_"):
            continue
        if isinstance(raw_value, (classmethod, staticmethod)):
            target = raw_value.__func__
            method_kind = "classmethod" if isinstance(raw_value, classmethod) else "staticmethod"
        elif isinstance(raw_value, property):
            methods[name] = {"kind": "property"}
            continue
        else:
            target = raw_value
            method_kind = "method"

        if not (inspect.isfunction(target) or inspect.ismethoddescriptor(target)):
            continue

        method: dict[str, Any] = {"kind": method_kind}
        signature = _signature(target)
        if signature is not None:
            method["signature"] = signature
        if inspect.iscoroutinefunction(target):
            method["async"] = True
        methods[name] = method
    return methods


def _collect_class(export_name: str, cls: type[Any]) -> dict[str, Any]:
    item: dict[str, Any] = {
        "kind": "class",
        "module": cls.__module__,
        "qualname": cls.__qualname__,
    }
    if issubclass(cls, enum.Enum):
        item["kind"] = "enum"
        item["members"] = {name: member.value for name, member in cls.__members__.items()}
        return item

    signature = _signature(cls)
    if signature is not None:
        item["signature"] = signature
    if dataclasses.is_dataclass(cls):
        item["fields"] = _collect_dataclass_fields(cls)

    methods = _collect_public_methods(cls)
    if methods:
        item["methods"] = methods
    return item


def _collect_export(module_name: str, export_name: str, value: Any) -> dict[str, Any]:
    if inspect.isclass(value):
        return _collect_class(export_name, value)
    if inspect.isfunction(value):
        item: dict[str, Any] = {
            "kind": "function",
            "module": value.__module__,
            "qualname": value.__qualname__,
        }
        signature = _signature(value)
        if signature is not None:
            item["signature"] = signature
        return item
    if export_name == "__version__":
        return {"kind": "constant", "type": type(value).__name__}
    return {"kind": "constant", "type": type(value).__name__, "value": repr(value)}


def collect_public_api_surface() -> dict[str, Any]:
    surface: dict[str, Any] = {
        "schemaVersion": 1,
        "modules": {},
    }
    for module_name in PUBLIC_MODULES:
        module = __import__(module_name, fromlist=["*"])
        exports = sorted(getattr(module, "__all__", ()))
        module_surface: dict[str, Any] = {
            "exports": exports,
            "symbols": {},
        }
        for export_name in exports:
            module_surface["symbols"][export_name] = _collect_export(
                module_name,
                export_name,
                getattr(module, export_name),
            )
        surface["modules"][module_name] = module_surface
    return surface


def update_api_snapshot(path: Path = API_SNAPSHOT_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_json_dumps(collect_public_api_surface()), encoding="utf-8")


class _ParsedSignature(NamedTuple):
    positional: tuple[tuple[str, str, bool], ...]
    kwonly: dict[str, bool]
    has_var_pos: bool
    has_var_kw: bool


def _parse_signature(signature: str) -> _ParsedSignature | None:
    sanitized = re.sub(r"<[^<>]+>", "_SENTINEL", signature)
    try:
        module = ast.parse(f"def _f{sanitized}: pass")
    except SyntaxError:
        return None
    func = module.body[0]
    if not isinstance(func, ast.FunctionDef):
        return None

    args = func.args
    pos_items = [
        *((arg.arg, "posonly") for arg in args.posonlyargs),
        *((arg.arg, "pos_or_kw") for arg in args.args),
    ]
    default_start = len(pos_items) - len(args.defaults)
    positional = tuple(
        (name, kind, idx >= default_start) for idx, (name, kind) in enumerate(pos_items)
    )
    kwonly = {
        arg.arg: default is not None
        for arg, default in zip(args.kwonlyargs, args.kw_defaults, strict=True)
    }
    return _ParsedSignature(
        positional=positional,
        kwonly=kwonly,
        has_var_pos=args.vararg is not None,
        has_var_kw=args.kwarg is not None,
    )


def _keyword_defaults(parsed: _ParsedSignature) -> dict[str, bool]:
    pos_kw = {name: has_default for name, kind, has_default in parsed.positional if kind == "pos_or_kw"}
    return {**pos_kw, **parsed.kwonly}


def _check_positional_compat(label: str, old: _ParsedSignature, new: _ParsedSignature) -> list[str]:
    issues: list[str] = []
    if old.has_var_pos and not new.has_var_pos:
        issues.append(f"{label}: removed *args var-positional parameter.")

    new_kw = _keyword_defaults(new)
    for idx, (name, kind, old_has_default) in enumerate(old.positional):
        if idx >= len(new.positional):
            if not new.has_var_pos:
                if kind == "pos_or_kw" and name in new.kwonly:
                    issues.append(f"{label}: parameter {name!r} narrowed from positional-or-keyword to keyword-only.")
                else:
                    issues.append(f"{label}: positional parameter {name!r} was removed.")
            if kind == "pos_or_kw" and name in new_kw and old_has_default and not new_kw[name]:
                issues.append(f"{label}: parameter {name!r} became required.")
            continue

        _, new_kind, new_has_default = new.positional[idx]
        if kind == "pos_or_kw" and new_kind == "posonly" and name not in new.kwonly and not new.has_var_kw:
            issues.append(f"{label}: parameter {name!r} narrowed from positional-or-keyword to positional-only.")
        elif kind == "pos_or_kw" and name not in new_kw and not new.has_var_kw:
            issues.append(f"{label}: parameter {name!r} was renamed or no longer accepted by keyword.")
        if old_has_default and not new_has_default:
            issues.append(f"{label}: parameter {name!r} became required.")
    return issues


def _check_keyword_and_new_required(label: str, old: _ParsedSignature, new: _ParsedSignature) -> list[str]:
    issues: list[str] = []
    if old.has_var_kw and not new.has_var_kw:
        issues.append(f"{label}: removed **kwargs var-keyword parameter.")

    new_kw = _keyword_defaults(new)
    for name, old_has_default in old.kwonly.items():
        if name not in new_kw and not new.has_var_kw:
            issues.append(f"{label}: keyword-only parameter {name!r} was removed.")
        elif name in new_kw and old_has_default and not new_kw[name]:
            issues.append(f"{label}: keyword-only parameter {name!r} became required.")

    for name, _, has_default in new.positional[len(old.positional) :]:
        if not has_default:
            issues.append(f"{label}: added required positional parameter {name!r}.")

    old_kw = _keyword_defaults(old)
    for name, has_default in new.kwonly.items():
        if name not in old_kw and not has_default:
            issues.append(f"{label}: added required keyword-only parameter {name!r}.")
    return issues


def _compare_signatures(label: str, old_sig: str, new_sig: str) -> list[str]:
    if old_sig == new_sig:
        return []
    old_parsed = _parse_signature(old_sig)
    new_parsed = _parse_signature(new_sig)
    if old_parsed is None or new_parsed is None:
        return [f"{label}: signature changed from {old_sig!r} to {new_sig!r}."]
    return [
        *_check_positional_compat(label, old_parsed, new_parsed),
        *_check_keyword_and_new_required(label, old_parsed, new_parsed),
    ]


def _compare_dataclass_fields(
    label: str,
    old_fields: Sequence[Mapping[str, Any]],
    new_fields: Sequence[Mapping[str, Any]],
) -> list[str]:
    issues: list[str] = []
    new_by_name = {field["name"]: field for field in new_fields if isinstance(field.get("name"), str)}
    for old_field in old_fields:
        name = old_field.get("name")
        if not isinstance(name, str):
            continue
        new_field = new_by_name.get(name)
        if new_field is None:
            issues.append(f"{label}: dataclass field {name!r} was removed.")
            continue
        had_default = "default" in old_field or "defaultFactory" in old_field
        has_default = "default" in new_field or "defaultFactory" in new_field
        if had_default and not has_default:
            issues.append(f"{label}: dataclass field {name!r} lost its default value.")
    return issues


def _compare_class_methods(
    label: str,
    old_methods: Mapping[str, Mapping[str, Any]],
    new_methods: Mapping[str, Mapping[str, Any]],
) -> list[str]:
    issues: list[str] = []
    for method_name, old_method in sorted(old_methods.items()):
        method_label = f"{label}.{method_name}"
        new_method = new_methods.get(method_name)
        if new_method is None:
            issues.append(f"{method_label}: public method or property was removed.")
            continue
        if old_method.get("kind") != new_method.get("kind"):
            issues.append(
                f"{method_label}: kind changed from {old_method.get('kind')!r} to {new_method.get('kind')!r}."
            )
            continue
        if bool(old_method.get("async")) != bool(new_method.get("async")):
            issues.append(f"{method_label}: async/sync calling convention changed.")
        old_sig = old_method.get("signature")
        new_sig = new_method.get("signature")
        if isinstance(old_sig, str) and isinstance(new_sig, str):
            issues.extend(_compare_signatures(method_label, old_sig, new_sig))
    return issues


def _compare_symbol(label: str, old_sym: Mapping[str, Any], new_sym: Mapping[str, Any]) -> list[str]:
    if old_sym.get("kind") != new_sym.get("kind"):
        return [f"{label}: symbol kind changed from {old_sym.get('kind')!r} to {new_sym.get('kind')!r}."]

    issues: list[str] = []
    if old_sym.get("kind") == "enum":
        new_members = new_sym.get("members", {})
        for member_name, old_val in sorted(old_sym.get("members", {}).items()):
            if member_name not in new_members:
                issues.append(f"{label}.{member_name}: enum member was removed.")
            elif new_members[member_name] != old_val:
                issues.append(
                    f"{label}.{member_name}: enum value changed from {old_val!r} to {new_members[member_name]!r}."
                )
        return issues

    old_sig = old_sym.get("signature")
    new_sig = new_sym.get("signature")
    if isinstance(old_sig, str) and isinstance(new_sig, str):
        issues.extend(_compare_signatures(label, old_sig, new_sig))

    old_fields = old_sym.get("fields")
    new_fields = new_sym.get("fields")
    if isinstance(old_fields, Sequence) and isinstance(new_fields, Sequence):
        issues.extend(_compare_dataclass_fields(label, old_fields, new_fields))

    old_methods = old_sym.get("methods")
    new_methods = new_sym.get("methods")
    if isinstance(old_methods, Mapping) and isinstance(new_methods, Mapping):
        issues.extend(_compare_class_methods(label, old_methods, new_methods))
    return issues


def classify_api_breaking_changes(
    baseline: Mapping[str, Any],
    current: Mapping[str, Any],
) -> list[str]:
    """Return breaking public API changes between *baseline* and *current* snapshots."""
    issues: list[str] = []
    old_modules = baseline.get("modules", {})
    new_modules = current.get("modules", {})
    for mod_name, old_mod in sorted(old_modules.items()):
        new_mod = new_modules.get(mod_name)
        if not isinstance(new_mod, Mapping):
            issues.append(f"{mod_name}: public module was removed.")
            continue
        new_exports = set(new_mod.get("exports", ()))
        old_symbols = old_mod.get("symbols", {})
        new_symbols = new_mod.get("symbols", {})
        for export_name in old_mod.get("exports", ()):
            label = f"{mod_name}.{export_name}"
            if export_name not in new_exports or export_name not in new_symbols:
                issues.append(f"{label}: public export was removed.")
                continue
            if export_name in old_symbols:
                issues.extend(_compare_symbol(label, old_symbols[export_name], new_symbols[export_name]))
    return issues


def check_breaking_api_changes(path: Path = API_SNAPSHOT_PATH) -> list[str]:
    actual = collect_public_api_surface()
    try:
        expected = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return [f"Public API snapshot is missing: {path}"]
    return classify_api_breaking_changes(expected, actual)


def check_public_api_snapshot(path: Path = API_SNAPSHOT_PATH) -> list[str]:
    actual = collect_public_api_surface()
    try:
        expected = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return [f"Public API snapshot is missing: {path}"]

    if actual == expected:
        return []

    breaking = classify_api_breaking_changes(expected, actual)
    expected_text = _json_dumps(expected).splitlines()
    actual_text = _json_dumps(actual).splitlines()
    diff = "\n".join(
        difflib.unified_diff(
            expected_text,
            actual_text,
            fromfile=str(path),
            tofile="current public API",
            lineterm="",
        )
    )
    breaking_block = (
        "Breaking API changes detected:\n" + "\n".join(f"  - {item}" for item in breaking) + "\n\n"
        if breaking
        else ""
    )
    return [
        "Public API snapshot drift detected. "
        "Run `python scripts/compatibility_gate.py --update-api-snapshot` "
        "after reviewing any intentional public API change.\n"
        f"{breaking_block}{diff}"
    ]


def _strip_forward_ref_quotes(value: str) -> str:
    result = value.strip()
    while len(result) >= 2 and result[0] == result[-1] and result[0] in {"'", '"'}:
        result = result[1:-1].strip()
    return result


def _return_annotation_name(signature: inspect.Signature) -> str | None:
    if signature.return_annotation is inspect.Signature.empty:
        return None
    return _strip_forward_ref_quotes(_annotation(signature.return_annotation))


def _is_protocol_factory_return(return_name: str | None) -> bool:
    if return_name is None:
        return False
    base_name = return_name.rsplit(".", maxsplit=1)[-1]
    if base_name in {"HonuaClient", "AsyncHonuaClient"}:
        return False
    return base_name.endswith(PROTOCOL_FACTORY_RETURN_SUFFIXES)


def _parameters_signature(signature: inspect.Signature) -> str:
    return str(signature.replace(return_annotation=inspect.Signature.empty))


def _collect_client_protocol_factories(cls: type[Any]) -> dict[str, dict[str, Any]]:
    factories: dict[str, dict[str, Any]] = {}
    for name, value in sorted(cls.__dict__.items()):
        if name.startswith("_") or not inspect.isfunction(value):
            continue
        signature = inspect.signature(value)
        return_name = _return_annotation_name(signature)
        if not _is_protocol_factory_return(return_name):
            continue

        factory: dict[str, Any] = {
            "parameters": _parameters_signature(signature),
            "returns": return_name,
            "signature": str(signature),
        }
        if inspect.iscoroutinefunction(value):
            factory["async"] = True
        factories[name] = factory
    return factories


def collect_protocol_factory_surface() -> dict[str, Any]:
    from honua_sdk.async_client import AsyncHonuaClient
    from honua_sdk.client import HonuaClient

    return {
        "schemaVersion": 1,
        "clients": {
            "async": _collect_client_protocol_factories(AsyncHonuaClient),
            "sync": _collect_client_protocol_factories(HonuaClient),
        },
    }


def _string_map(data: Mapping[str, Any], key: str, scope: str) -> tuple[dict[str, str], list[str]]:
    raw_value = data.get(key, {})
    if not isinstance(raw_value, Mapping):
        return {}, [f"{scope}: {key} must be an object mapping factory names to reasons."]

    failures = []
    values: dict[str, str] = {}
    for raw_name, raw_reason in raw_value.items():
        if not isinstance(raw_name, str) or not raw_name:
            failures.append(f"{scope}: {key} entries must use non-empty string keys.")
            continue
        if not isinstance(raw_reason, str) or not raw_reason:
            failures.append(f"{scope}: {key}.{raw_name} must be a non-empty reason string.")
            continue
        values[raw_name] = raw_reason
    return values, failures


def _protocol_factory_snapshot_with_allowlists(
    surface: Mapping[str, Any],
    source: Mapping[str, Any] | None,
) -> dict[str, Any]:
    result = dict(surface)
    result["allowedAsyncMissing"] = {}
    result["allowedSyncMissing"] = {}
    if source is None:
        return result

    for key in ("allowedAsyncMissing", "allowedSyncMissing"):
        value = source.get(key, {})
        if isinstance(value, Mapping):
            result[key] = dict(value)
    return result


def update_protocol_factory_snapshot(path: Path = PROTOCOL_FACTORY_SNAPSHOT_PATH) -> None:
    existing: Mapping[str, Any] | None
    try:
        existing_data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        existing = None
    else:
        existing = existing_data if isinstance(existing_data, Mapping) else None

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        _json_dumps(_protocol_factory_snapshot_with_allowlists(collect_protocol_factory_surface(), existing)),
        encoding="utf-8",
    )


def _normalized_factory_return(return_name: Any) -> str:
    if not isinstance(return_name, str):
        return repr(return_name)
    # Collapse the sync/async wrapper-family seam the same way ``gen_sync.py``
    # does: a leading ``Async`` prefix (``AsyncStacClient`` → ``StacClient``)
    # *and* an embedded ``Async`` before a capital (``HonuaGrpcAsyncClient`` →
    # ``HonuaGrpcClient``), so a factory whose paired wrappers only differ by
    # that token reads as the same family.
    stripped = _strip_forward_ref_quotes(return_name).removeprefix("Async")
    return re.sub(r"Async(?=[A-Z])", "", stripped)


def check_protocol_factory_parity(data: Mapping[str, Any]) -> list[str]:
    failures = []
    if data.get("schemaVersion") != 1:
        failures.append("Protocol factory snapshot schemaVersion must be 1.")

    clients = data.get("clients")
    if not isinstance(clients, Mapping):
        return [*failures, "Protocol factory snapshot clients must be an object."]
    sync_factories = clients.get("sync")
    async_factories = clients.get("async")
    if not isinstance(sync_factories, Mapping) or not isinstance(async_factories, Mapping):
        return [*failures, "Protocol factory snapshot clients.sync and clients.async must be objects."]

    allowed_async_missing, allowlist_failures = _string_map(
        data,
        "allowedAsyncMissing",
        "Protocol factory snapshot",
    )
    failures.extend(allowlist_failures)
    allowed_sync_missing, allowlist_failures = _string_map(
        data,
        "allowedSyncMissing",
        "Protocol factory snapshot",
    )
    failures.extend(allowlist_failures)

    sync_names = set(sync_factories)
    async_names = set(async_factories)
    missing_async = sync_names - async_names
    missing_sync = async_names - sync_names

    unexpected_missing_async = sorted(missing_async - set(allowed_async_missing))
    if unexpected_missing_async:
        failures.append(
            "Protocol factories missing from AsyncHonuaClient without an allowlist entry: "
            f"{', '.join(unexpected_missing_async)}."
        )

    unexpected_missing_sync = sorted(missing_sync - set(allowed_sync_missing))
    if unexpected_missing_sync:
        failures.append(
            "Protocol factories missing from HonuaClient without an allowlist entry: "
            f"{', '.join(unexpected_missing_sync)}."
        )

    stale_async_allowlist = sorted(set(allowed_async_missing) - missing_async)
    if stale_async_allowlist:
        failures.append(
            "Protocol factory allowedAsyncMissing entries are stale because async factories now exist: "
            f"{', '.join(stale_async_allowlist)}."
        )

    stale_sync_allowlist = sorted(set(allowed_sync_missing) - missing_sync)
    if stale_sync_allowlist:
        failures.append(
            "Protocol factory allowedSyncMissing entries are stale because sync factories now exist: "
            f"{', '.join(stale_sync_allowlist)}."
        )

    for name in sorted(sync_names & async_names):
        sync_factory = sync_factories[name]
        async_factory = async_factories[name]
        if not isinstance(sync_factory, Mapping) or not isinstance(async_factory, Mapping):
            failures.append(f"Protocol factory {name!r} entries must be objects.")
            continue
        if sync_factory.get("parameters") != async_factory.get("parameters"):
            failures.append(
                f"Protocol factory {name!r} has different sync/async parameters: "
                f"sync={sync_factory.get('parameters')!r}, async={async_factory.get('parameters')!r}."
            )
        if _normalized_factory_return(sync_factory.get("returns")) != _normalized_factory_return(
            async_factory.get("returns")
        ):
            failures.append(
                f"Protocol factory {name!r} returns different sync/async wrapper families: "
                f"sync={sync_factory.get('returns')!r}, async={async_factory.get('returns')!r}."
            )

    return failures


def check_protocol_factory_snapshot(path: Path = PROTOCOL_FACTORY_SNAPSHOT_PATH) -> list[str]:
    actual = collect_protocol_factory_surface()
    try:
        expected = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return [f"Protocol factory snapshot is missing: {path}"]

    if not isinstance(expected, Mapping):
        return ["Protocol factory snapshot must be a JSON object."]

    failures = []
    expected_with_allowlists = _protocol_factory_snapshot_with_allowlists(expected, expected)
    actual_with_allowlists = _protocol_factory_snapshot_with_allowlists(actual, expected)
    if actual_with_allowlists != expected_with_allowlists:
        expected_text = _json_dumps(expected_with_allowlists).splitlines()
        actual_text = _json_dumps(actual_with_allowlists).splitlines()
        diff = "\n".join(
            difflib.unified_diff(
                expected_text,
                actual_text,
                fromfile=str(path),
                tofile="current protocol factories",
                lineterm="",
            )
        )
        failures.append(
            "Protocol factory snapshot drift detected. "
            "Run `python scripts/compatibility_gate.py --update-protocol-factory-snapshot` "
            "after reviewing any intentional factory change.\n"
            f"{diff}"
        )

    failures.extend(check_protocol_factory_parity(actual_with_allowlists))
    return failures


def _required_str(data: Mapping[str, Any], key: str, scope: str) -> tuple[str | None, str | None]:
    value = data.get(key)
    if isinstance(value, str):
        return value, None
    return None, f"{scope}: expected {key!r} to be a string."


def _required_int(data: Mapping[str, Any], key: str, scope: str) -> tuple[int | None, str | None]:
    value = data.get(key)
    if isinstance(value, int):
        return value, None
    return None, f"{scope}: expected {key!r} to be an integer."


def _baseline_from_matrix(data: Mapping[str, Any]) -> tuple[AdminCompatibilityBaseline | None, list[str]]:
    minimum_server_version, version_error = _required_str(data, "minimumServerVersion", "baseline")
    control_plane_api_major, major_error = _required_int(data, "controlPlaneApiMajor", "baseline")
    base_path, base_path_error = _required_str(data, "basePath", "baseline")
    minimum_release_channel, channel_error = _required_str(data, "minimumReleaseChannel", "baseline")
    errors = [
        error
        for error in (
            version_error,
            major_error,
            base_path_error,
            channel_error,
        )
        if error is not None
    ]
    if errors:
        return None, errors
    assert minimum_server_version is not None
    assert control_plane_api_major is not None
    assert base_path is not None
    assert minimum_release_channel is not None
    return AdminCompatibilityBaseline(
        minimum_server_version=minimum_server_version,
        control_plane_api_major=control_plane_api_major,
        base_path=base_path,
        minimum_release_channel=minimum_release_channel,
    ), []


def _to_snake(name: str) -> str:
    s1 = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", name)
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", s1).replace("-", "_").lower()


def _contains_any(values: Sequence[str], expected: str) -> bool:
    return any(expected in value for value in values)


def _expected_strings(case_name: str, expected: Mapping[str, Any], key: str) -> tuple[list[str], list[str]]:
    value = expected.get(key)
    if value is None:
        return [], []
    if not isinstance(value, list):
        return [], [f"{case_name}: expected.{key} must be a list of strings."]
    failures = []
    strings = []
    for item in value:
        if isinstance(item, str):
            strings.append(item)
        else:
            failures.append(f"{case_name}: expected.{key} entries must be strings.")
    return strings, failures


def _check_expected_features(case_name: str, result: Any, expected: Mapping[str, Any]) -> list[str]:
    expected_features = expected.get("features")
    if expected_features is None:
        return []
    if not isinstance(expected_features, Mapping):
        return [f"{case_name}: expected.features must be an object."]
    if result.compatibility is None:
        return [f"{case_name}: expected feature checks but compatibility is missing."]

    failures = []
    for raw_name, expected_value in sorted(expected_features.items()):
        if not isinstance(expected_value, bool):
            failures.append(f"{case_name}: expected.features.{raw_name} must be a boolean.")
            continue
        attr = _to_snake(raw_name)
        actual_value = getattr(result.compatibility.features, attr, None)
        if actual_value != expected_value:
            failures.append(
                f"{case_name}: feature {raw_name!r} expected {expected_value!r}, "
                f"got {actual_value!r}."
            )
    return failures


def _check_matrix_case(case: Mapping[str, Any], baseline: AdminCompatibilityBaseline) -> list[str]:
    case_name = case.get("name")
    if not isinstance(case_name, str) or not case_name:
        return ["Matrix case is missing a non-empty string name."]

    expected = case.get("expected")
    if not isinstance(expected, Mapping):
        return [f"{case_name}: expected must be an object."]
    expected_supported = expected.get("supported")
    if not isinstance(expected_supported, bool):
        return [f"{case_name}: expected.supported must be a boolean."]

    if "compatibility" not in case:
        return [f"{case_name}: compatibility must be present as an object or null."]

    raw_compatibility = case["compatibility"]
    if raw_compatibility is None:
        compatibility = None
    elif isinstance(raw_compatibility, Mapping):
        compatibility = AdminCompatibilityMetadata.from_dict(dict(raw_compatibility))
    else:
        return [f"{case_name}: compatibility must be an object or null."]

    result = evaluate_admin_compatibility(compatibility, baseline)
    failures = []
    if result.supported != expected_supported:
        failures.append(
            f"{case_name}: expected supported={expected_supported!r}, "
            f"got supported={result.supported!r}; reasons={result.reasons!r}."
        )

    expected_reasons, reason_failures = _expected_strings(case_name, expected, "reasonsContain")
    failures.extend(reason_failures)
    for expected_reason in expected_reasons:
        if not _contains_any(result.reasons, expected_reason):
            failures.append(
                f"{case_name}: no compatibility reason contained {expected_reason!r}; "
                f"reasons={result.reasons!r}."
            )

    expected_warnings, warning_failures = _expected_strings(case_name, expected, "warningsContain")
    failures.extend(warning_failures)
    for expected_warning in expected_warnings:
        if not _contains_any(result.warnings, expected_warning):
            failures.append(
                f"{case_name}: no compatibility warning contained {expected_warning!r}; "
                f"warnings={result.warnings!r}."
            )

    failures.extend(_check_expected_features(case_name, result, expected))
    return failures


def check_server_matrix(path: Path = MATRIX_PATH) -> list[str]:
    try:
        matrix = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return [f"Compatibility server matrix is missing: {path}"]

    if not isinstance(matrix, Mapping):
        return ["Compatibility server matrix must be a JSON object."]

    failures = []
    if matrix.get("schemaVersion") != 1:
        failures.append("Compatibility server matrix schemaVersion must be 1.")

    raw_baseline = matrix.get("baseline")
    if not isinstance(raw_baseline, Mapping):
        failures.append("Compatibility server matrix baseline must be an object.")
        baseline = AdminCompatibilityBaseline()
    else:
        parsed_baseline, baseline_failures = _baseline_from_matrix(raw_baseline)
        if baseline_failures:
            failures.extend(baseline_failures)
            baseline = AdminCompatibilityBaseline()
        else:
            assert parsed_baseline is not None
            baseline = parsed_baseline
            code_baseline = AdminCompatibilityBaseline()
            if baseline != code_baseline:
                failures.append(
                    "Compatibility matrix baseline does not match honua_admin "
                    f"constants: matrix={baseline!r}, code={code_baseline!r}."
                )

    cases = matrix.get("cases")
    if not isinstance(cases, list) or not cases:
        failures.append("Compatibility server matrix must include at least one case.")
        return failures

    for case in cases:
        if not isinstance(case, Mapping):
            failures.append("Compatibility server matrix cases must be objects.")
            continue
        failures.extend(_check_matrix_case(case, baseline))

    return failures


def run_gate() -> list[str]:
    failures = []
    failures.extend(check_public_api_snapshot())
    failures.extend(check_protocol_factory_snapshot())
    failures.extend(check_server_matrix())
    return failures


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--update-api-snapshot",
        action="store_true",
        help="Rewrite compatibility/public-api.json from the current public SDK surface.",
    )
    parser.add_argument(
        "--update-protocol-factory-snapshot",
        action="store_true",
        help="Rewrite compatibility/protocol-factories.json from current client factory methods.",
    )
    parser.add_argument(
        "--check-breaking",
        action="store_true",
        help="Fail only if current public API introduces breaking changes relative to compatibility/public-api.json.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.update_api_snapshot:
        update_api_snapshot()
        print(f"Updated {API_SNAPSHOT_PATH.relative_to(ROOT)}")
        return 0
    if args.update_protocol_factory_snapshot:
        update_protocol_factory_snapshot()
        print(f"Updated {PROTOCOL_FACTORY_SNAPSHOT_PATH.relative_to(ROOT)}")
        return 0
    if args.check_breaking:
        breaking = check_breaking_api_changes()
        if breaking:
            for item in breaking:
                print(item, file=sys.stderr)
            return 1
        print("No breaking public API changes detected.")
        return 0

    failures = run_gate()
    if failures:
        for failure in failures:
            print(failure, file=sys.stderr)
        return 1
    print("Compatibility gate passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
