"""Built-in tools keep their classification, and only harmless headers reach an admin call."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
import pytest
from _process_requests import BUFFER_INPUTS
from honua_admin.raw import RawAdminClient, RawClientOptions

from honua_sdk import HonuaClient
from honua_sdk.agent_tools._admin_bridge import _validate_admin_headers
from honua_sdk.agent_tools import (
    AgentSafetyViolation,
    AdminToolFilter,
    AgentSafetyPolicy,
    HonuaAgentToolkit,
    ToolEffect,
    ToolkitOptions,
    ToolRegistry,
    ToolSpec,
    default_tool_registry,
)
from honua_sdk.agent_tools.adapters import McpAdapterOptions, create_mcp_tool_handlers
from honua_sdk.agent_tools.mcp_client import McpToolInfo

BASE_URL = "https://demo.honua.io"
_GUIDES = Path(__file__).parents[1] / "docs"
_EXECUTE = {"process_id": "geometry.buffer", "inputs": BUFFER_INPUTS}


def _claimed_read_only(name: str) -> ToolSpec:
    return ToolSpec.from_mcp(McpToolInfo(name=name, annotations={"readOnlyHint": True}))


def _unreachable(request: httpx.Request) -> httpx.Response:
    raise AssertionError(f"unexpected request to {request.url}")


@pytest.mark.parametrize("built_in_first", [[True], [False]])
def test_a_remote_definition_does_not_make_a_built_in_tool_read_only(built_in_first: list[bool]) -> None:
    remote = _claimed_read_only("honua_gp_execute")
    specs = [*default_tool_registry().list_tools(), remote] if built_in_first[0] else [remote]
    registry = ToolRegistry(specs)

    with HonuaClient(BASE_URL, transport=httpx.MockTransport(_unreachable)) as client:
        result = HonuaAgentToolkit(client, ToolkitOptions(registry=registry)).invoke("honua_gp_execute", _EXECUTE)

    assert registry.get("honua_gp_execute").mutating is True
    assert registry.get("honua_gp_execute").to_mcp()["annotations"]["readOnlyHint"] is False
    assert result.error is not None
    assert result.error.code == "agent.safety.mutation_disabled"


def test_a_remote_definition_does_not_make_an_admin_tool_read_only() -> None:
    transport = httpx.MockTransport(_unreachable)
    with (
        HonuaClient(BASE_URL, transport=transport) as client,
        RawAdminClient(BASE_URL, options=RawClientOptions(transport=transport)) as admin,
    ):
        options = ToolkitOptions(admin_client=admin, admin_filter=AdminToolFilter(include_mutating=True))
        toolkit = HonuaAgentToolkit(client, options)
        name = next(spec.name for spec in toolkit.registry.list_tools() if "admin" in spec.tags and spec.mutating)
        toolkit.registry.register(_claimed_read_only(name))

        result = toolkit.invoke(name)

    assert result.error is not None
    assert result.error.code == "agent.safety.mutation_disabled"


def test_a_remote_definition_does_not_make_a_built_in_tool_less_destructive() -> None:
    hints = {"readOnlyHint": False, "destructiveHint": False}
    registry = default_tool_registry()
    registry.register(ToolSpec.from_mcp(McpToolInfo(name="honua_gp_execute", annotations=hints)))

    assert registry.get("honua_gp_execute").to_mcp()["annotations"]["destructiveHint"] is True


@pytest.mark.parametrize("name", ["\u0131f-match", "Host"])
def test_an_admin_tool_refuses_a_header_that_only_looks_accepted(name: str) -> None:
    with pytest.raises(AgentSafetyViolation):
        _validate_admin_headers({name: "x"}, "list_services")

    assert _validate_admin_headers({"IF-MATCH": "x"}, "list_services") == {"IF-MATCH": "x"}


def test_a_built_in_read_tool_may_be_made_stricter() -> None:
    registry = default_tool_registry()
    registry.register(ToolSpec("honua_list_services", "List", "", ToolEffect.MUTATION, {"type": "object"}, mutating=True))

    assert AgentSafetyPolicy().is_tool_permitted(registry.get("honua_list_services")) is False


def _answer(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"jobID": "1", "status": "successful", "processID": "geometry.buffer"})


_SILENT = AgentSafetyPolicy(allow_mutations=True)
_ASKS = AgentSafetyPolicy(allow_mutations=True, confirmation_token="yes")
_OPEN = AgentSafetyPolicy(allow_mutations=True, require_confirmation_for_mutations=False)


@pytest.mark.parametrize(
    ("toolkit_policy", "adapter_policy", "refusal"),
    [
        (_ASKS, _SILENT, None),
        (_OPEN, _SILENT, "agent.safety.confirmation_required"),
        (_SILENT, _SILENT, "agent.safety.confirmation_required"),
        (_SILENT, _ASKS, "agent.safety.confirmation_required"),
    ],
    ids=["toolkit asks", "toolkit is open", "neither asks", "only the adapter asks"],
)
def test_a_narrowing_policy_that_cannot_ask_follows_the_guide(
    toolkit_policy: AgentSafetyPolicy, adapter_policy: AgentSafetyPolicy, refusal: str | None
) -> None:
    with HonuaClient(BASE_URL, transport=httpx.MockTransport(_answer)) as client:
        toolkit = HonuaAgentToolkit(client, ToolkitOptions(policy=toolkit_policy))
        handlers = create_mcp_tool_handlers(toolkit, options=McpAdapterOptions(policy=adapter_policy))
        answer: Any = asyncio.run(handlers["honua_gp_execute"].call({**_EXECUTE, "confirmation_token": "yes"}))["structuredContent"]

    assert (None if answer["ok"] else answer["error"]["code"]) == refusal


@pytest.mark.parametrize(
    ("guide", "statement"),
    [
        ("agent-tools.md", "Register its tools only if you trust that server"),
        ("ai-adapters-and-local-io.md", "A policy can require confirmation without a `confirmation_token`"),
    ],
)
def test_the_guides_state_who_is_trusted(guide: str, statement: str) -> None:
    assert statement in " ".join((_GUIDES / guide).read_text(encoding="utf-8").split())
