"""Tests for honua_sdk.agent_tools JSON-Schema definitions, registry, and admin bridge."""

from __future__ import annotations

import pytest

import honua_sdk
from honua_sdk.agent_tools import (
    CORE_TOOL_SPECS,
    AgentSafetyPolicy,
    ToolEffect,
    ToolRegistry,
    ToolSpec,
    default_tool_registry,
)

EXPECTED_CORE_TOOLS = (
    "honua_query_features",
    "honua_describe_layer",
    "honua_list_services",
    "honua_list_layers",
    "honua_layer_count",
    "honua_layer_extent",
    "honua_layer_statistics",
    "honua_list_scenes",
    "honua_resolve_scene",
    "honua_portal_search",
    "honua_gp_list_processes",
    "honua_gp_describe_process",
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


def test_default_registry_contains_no_admin_raw_operations() -> None:
    names = [spec.name for spec in default_tool_registry().list_tools()]
    assert not any(name.startswith("honua_admin_") for name in names)
