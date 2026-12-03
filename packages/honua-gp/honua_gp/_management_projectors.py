"""Projection adapters for server-backed management tools.

Covers:
* ``management.Merge`` -> ``overlay.merge``
* ``management.Append`` -> ``data-management.append``
* ``management.CalculateField`` -> ``transform.computed-field``
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from ._errors import HonuaGpConfigurationError
from ._geojson import ensure_compatible_crs, materialize_feature_collection, parse_field_map
from ._overlay_projectors import (
    audit_collection_tag,
    extract_single_source,
    extract_two_layers,
)
from ._projector_helpers import reject_flag, reject_if_set, reject_token, reserve_output
from ._session import HonuaSession

_SIMPLE_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
# Match single/double-quoted string literals (preserving escapes & doubled quotes)
# OR standalone !field! references outside quotes so literals like 'label !name!'
# are never rewritten.
_EXPR_TOKEN_RE = re.compile(
    r"'(?:\\.|''|[^'\\])*'"
    r'|"(?:\\.|""|[^"\\])*"'
    r"|!([A-Za-z_][A-Za-z0-9_]*)!"
)


def _normalize_compute_expression(expression: Any) -> str:
    if not isinstance(expression, str) or not expression.strip():
        raise HonuaGpConfigurationError(
            f"management.CalculateField requires a non-empty expression string; got {expression!r}."
        )
    return _EXPR_TOKEN_RE.sub(
        lambda match: match.group(1) if match.group(1) is not None else match.group(0),
        expression.strip(),
    )


def project_merge(bound: Mapping[str, Any], *, session: HonuaSession, projected: Any) -> None:
    reject_if_set(
        "management.Merge field_mappings", bound.get("field_mappings"),
        reason="custom field mappings are not modelled by overlay.merge.",
    )
    reject_flag(
        "management.Merge add_source", bound.get("add_source"),
        expected=("false", "ADD_SOURCE_INFO", "NO_SOURCE_INFO", "overlay.merge does not emit a MERGE_SRC column."),
    )
    first, second = extract_two_layers(bound.get("inputs"), tool="management.Merge")
    reserve_output(bound.get("output"), session=session, projected=projected)
    in_layer = materialize_feature_collection(first, session=session)
    merge_layer = materialize_feature_collection(second, session=session)
    common_srid = ensure_compatible_crs(in_layer, merge_layer, tool="management.Merge")
    projected.inputs = {"input": in_layer.collection, "merge": merge_layer.collection}
    projected.audit_inputs = {
        "input": audit_collection_tag(in_layer.where),
        "merge": audit_collection_tag(merge_layer.where),
    }
    projected.origin = in_layer.origin
    projected.srid = common_srid


def project_append(bound: Mapping[str, Any], *, session: HonuaSession, projected: Any) -> None:
    reject_token(
        "management.Append schema_type", bound.get("schema_type"),
        spec=(("NO_TEST",), "data-management.append projects source fields onto the target schema; pass 'NO_TEST'."),
    )
    reject_if_set(
        "management.Append subtype", bound.get("subtype"),
        reason="subtypes are not modelled by data-management.append.",
    )
    field_map = parse_field_map(bound.get("field_mapping"))
    source_ref = extract_single_source(bound.get("inputs"), tool="management.Append")
    target_ref = bound.get("target")
    expression = bound.get("expression")
    if expression is not None and not isinstance(expression, str):
        raise HonuaGpConfigurationError(
            f"management.Append expression={expression!r} must be a SQL filter string."
        )
    source_where = expression.strip() if isinstance(expression, str) and expression.strip() else None
    target_layer = materialize_feature_collection(target_ref, session=session)
    append_layer = materialize_feature_collection(source_ref, session=session, where=source_where)
    common_srid = ensure_compatible_crs(target_layer, append_layer, tool="management.Append")
    inputs: dict[str, Any] = {"input": target_layer.collection, "append": append_layer.collection}
    audit_inputs: dict[str, Any] = {
        "input": audit_collection_tag(target_layer.where),
        "append": audit_collection_tag(append_layer.where),
    }
    if field_map is not None:
        inputs["fieldMap"] = field_map
        audit_inputs["fieldMap"] = field_map
    projected.inputs = inputs
    projected.audit_inputs = audit_inputs
    projected.origin = target_layer.origin
    projected.srid = common_srid
    projected.output_name = target_ref if isinstance(target_ref, str) and target_ref else None
    projected.in_place_output = True


def project_calculate_field(bound: Mapping[str, Any], *, session: HonuaSession, projected: Any) -> None:
    reject_token(
        "management.CalculateField expression_type", bound.get("expression_type"),
        spec=(("PYTHON3", "PYTHON", "PYTHON_9.3", "SQL", "EXPRESSION"), "ARCADE is not modelled."),
    )
    reject_if_set(
        "management.CalculateField code_block", bound.get("code_block"),
        reason="custom Python/Arcade code blocks are not evaluated by transform.computed-field.",
    )
    reject_if_set(
        "management.CalculateField field_type", bound.get("field_type"),
        reason="creating typed schema columns is not modelled by transform.computed-field.",
    )
    reject_flag(
        "management.CalculateField enforce_domains",
        bound.get("enforce_domains"),
        expected=(
            "false",
            "ENFORCE_DOMAINS",
            "NO_ENFORCE_DOMAINS",
            "domains are not enforced by transform.computed-field.",
        ),
    )
    in_table = bound.get("in_table")
    field_name = bound.get("field")
    if not isinstance(field_name, str) or not _SIMPLE_IDENTIFIER_RE.fullmatch(field_name.strip()):
        raise HonuaGpConfigurationError(
            f"management.CalculateField field={field_name!r} must be a simple identifier (letters, digits, underscore)."
        )
    target_field = field_name.strip()
    expression = _normalize_compute_expression(bound.get("expression"))
    where_clause = bound.get("where_clause")
    extra_where = where_clause.strip() if isinstance(where_clause, str) and where_clause.strip() else None
    in_layer = materialize_feature_collection(in_table, session=session, where=extra_where)
    projected.inputs = {"input": in_layer.collection, "target": target_field, "expression": expression}
    projected.audit_inputs = {
        "input": audit_collection_tag(in_layer.where),
        "target": target_field,
        "expression": expression,
    }
    projected.origin = in_layer.origin
    projected.srid = in_layer.srid
    projected.output_name = in_table if isinstance(in_table, str) and in_table else None
    projected.in_place_output = True


MANAGEMENT_PROJECTORS = {
    "management.Append": project_append,
    "management.CalculateField": project_calculate_field,
    "management.Merge": project_merge,
}

__all__ = ["MANAGEMENT_PROJECTORS"]
