"""Breaking-change classifier for Honua Python SDK public API snapshots."""

from __future__ import annotations

import ast
import re
from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple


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

        new_name, new_kind, new_has_default = new.positional[idx]
        if kind == "pos_or_kw" and new_kind == "posonly" and name not in new.kwonly and not new.has_var_kw:
            issues.append(f"{label}: parameter {name!r} narrowed from positional-or-keyword to positional-only.")
        elif kind == "pos_or_kw" and new_name != name:
            if name in new_kw:
                issues.append(f"{label}: parameter {name!r} was reordered to {new_name!r} at position {idx}.")
            elif not new.has_var_kw:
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
    if isinstance(old_fields, Sequence):
        current_fields: Sequence[Mapping[str, Any]] = new_fields if isinstance(new_fields, Sequence) else ()
        issues.extend(_compare_dataclass_fields(label, old_fields, current_fields))

    old_methods = old_sym.get("methods")
    new_methods = new_sym.get("methods")
    if isinstance(old_methods, Mapping):
        current_methods: Mapping[str, Mapping[str, Any]] = new_methods if isinstance(new_methods, Mapping) else {}
        issues.extend(_compare_class_methods(label, old_methods, current_methods))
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
