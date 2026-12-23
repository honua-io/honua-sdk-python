"""Tests for honua_sdk.agent_tools JSON-Schema definitions, registry, and admin bridge."""

from __future__ import annotations

import pytest
from honua_admin.raw import ADMIN_API_OPERATION_COUNT, ADMIN_OPERATIONS

import honua_sdk
from honua_sdk.agent_tools import (
    CORE_TOOL_SPECS,
    AdminToolFilter,
    AgentSafetyPolicy,
    ToolEffect,
    ToolRegistry,
    ToolSpec,
    admin_tool_name,
    build_admin_raw_tool_schemas,
    default_tool_registry,
)

EXPECTED_CORE_TOOLS = (
    "honua_query_features",
    "honua_describe_layer",
    "honua_list_services",
    "honua_list_scenes",
    "honua_resolve_scene",
    "honua_portal_search",
    "honua_gp_list_processes",
    "honua_gp_execute",
    "honua_gp_get_job",
)


def test_top_level_honua_sdk_namespace_has_no_agent_tools_bloat() -> None:
    exported = set(honua_sdk.__all__)
    for name in ("HonuaAgentToolkit", "AgentSafetyPolicy", "ToolRegistry", "ToolSpec"):
        assert name not in exported


def test_core_tool_specs_cover_all_required_tools() -> None:
    names = tuple(spec.name for spec in CORE_TOOL_SPECS)
    assert names == EXPECTED_CORE_TOOLS
    for spec in CORE_TOOL_SPECS:
        assert spec.input_schema["type"] == "object"
        assert spec.input_schema["additionalProperties"] is False
        if spec.name == "honua_gp_execute":
            assert spec.mutating is True
            assert spec.effect is ToolEffect.JOB
        else:
            assert spec.mutating is False
            assert spec.effect is ToolEffect.READ


def test_registry_exports_openai_anthropic_and_mcp_formats() -> None:
    registry = default_tool_registry()
    read_only = AgentSafetyPolicy()

    openai_tools = registry.to_openai_tools(read_only)
    anthropic_tools = registry.to_anthropic_tools(read_only)
    mcp_tools = registry.to_mcp_tools(read_only)

    assert len(openai_tools) == len(EXPECTED_CORE_TOOLS) - 1
    assert all(item["type"] == "function" for item in openai_tools)
    assert all("parameters" in item["function"] for item in openai_tools)
    assert all("input_schema" in item for item in anthropic_tools)
    assert all("inputSchema" in item for item in mcp_tools)
    assert all(item["annotations"]["readOnlyHint"] is True for item in mcp_tools)
    assert all(item["annotations"]["destructiveHint"] is False for item in mcp_tools)
    assert "honua_gp_execute" not in {item["name"] for item in mcp_tools}

    mutating_policy = AgentSafetyPolicy(allow_mutations=True)
    mcp_with_gp = {item["name"]: item for item in registry.to_mcp_tools(mutating_policy)}
    assert "honua_gp_execute" in mcp_with_gp
    assert mcp_with_gp["honua_gp_execute"]["annotations"] == {
        "readOnlyHint": False,
        "destructiveHint": True,
    }


def test_registry_register_lookup_and_policy_filtering() -> None:
    registry = ToolRegistry()
    spec = ToolSpec(
        name="custom_read",
        title="Custom read",
        description="Read custom resource.",
        effect=ToolEffect.READ,
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
    )
    registry.register(spec)
    assert registry.has("custom_read") is True
    assert registry.get("custom_read") == spec
    assert len(registry.list_tools()) == 1

    denied = AgentSafetyPolicy(denied_tools=frozenset({"custom_read"}))
    assert registry.list_tools(denied) == ()

    with pytest.raises(ValueError, match="non-empty"):
        registry.register(
            ToolSpec(
                name="   ",
                title="Invalid",
                description="Invalid.",
                effect=ToolEffect.READ,
                input_schema={},
            )
        )


def test_admin_raw_tool_schemas_default_read_only_and_full_catalog() -> None:
    read_only_specs = build_admin_raw_tool_schemas()
    expected_read_count = sum(1 for op in ADMIN_OPERATIONS.values() if not op.mutating)
    assert len(read_only_specs) == expected_read_count
    assert all(not spec.mutating for spec in read_only_specs)
    assert all(spec.effect is ToolEffect.READ for spec in read_only_specs)

    all_specs = build_admin_raw_tool_schemas(AdminToolFilter(include_mutating=True))
    assert len(all_specs) == ADMIN_API_OPERATION_COUNT


def test_admin_raw_tool_schemas_extracts_path_params_and_filters() -> None:
    specs = build_admin_raw_tool_schemas(
        AdminToolFilter(
            operation_ids=frozenset({"acknowledgeObservabilityAlert", "SearchCoordinateSystemsV1"}),
            include_mutating=True,
            tool_prefix="adm_",
        )
    )
    by_name = {spec.name: spec for spec in specs}
    assert set(by_name) == {
        admin_tool_name("SearchCoordinateSystemsV1", "adm_"),
        admin_tool_name("acknowledgeObservabilityAlert", "adm_"),
    }

    ack_spec = by_name["adm_acknowledge_observability_alert"]
    assert ack_spec.mutating is True
    assert ack_spec.effect is ToolEffect.MUTATION
    assert "path_params" in ack_spec.input_schema["required"]
    path_props = ack_spec.input_schema["properties"]["path_params"]
    assert path_props["required"] == ["eventId"]
    assert "body" in ack_spec.input_schema["properties"]
    assert "confirmation_token" in ack_spec.input_schema["properties"]

    search_spec = by_name["adm_search_coordinate_systems_v1"]
    assert search_spec.mutating is False
    assert "required" not in search_spec.input_schema
    assert "confirmation_token" not in search_spec.input_schema["properties"]


def test_admin_raw_tool_schemas_tag_filtering_is_case_insensitive() -> None:
    specs = build_admin_raw_tool_schemas(AdminToolFilter(tags=frozenset({"import"})))
    assert specs
    for spec in specs:
        assert "import" in {tag.lower() for tag in spec.tags}
