"""MCP tool handlers and registry executors, which need no agent framework."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest

from _optional_libraries import hide_libraries

from honua_sdk.agent_tools import AgentSafetyPolicy, ToolResult, default_tool_registry
from honua_sdk.agent_tools.adapters import McpAdapterOptions, create_mcp_tool_handlers, register_mcp_tools
from honua_sdk.agent_tools.adapters._common import resolve_tool_source
from honua_sdk.agent_tools.adapters.mcp import _build_mcp_tool_descriptor, _to_native_call_result

_LIST_ONLY = AgentSafetyPolicy(allowed_tools=frozenset({"honua_list_services"}))


def test_handlers_enforce_the_policy_and_redact_secrets() -> None:
    registry = default_tool_registry()
    calls: list[tuple[str, dict[str, Any]]] = []

    def _exec(name: str, args: dict[str, Any]) -> dict[str, Any]:
        calls.append((name, dict(args)))
        return {"services": ["parcels"], "token": "must-redact"}

    policy = AgentSafetyPolicy(allowed_tools=frozenset({"honua_list_services", "honua_query_features"}), max_features=5)
    handlers = create_mcp_tool_handlers(registry, options=McpAdapterOptions(policy=policy, executor=_exec))
    assert set(handlers) == {"honua_list_services", "honua_query_features"}
    assert handlers["honua_list_services"].schema["annotations"]["readOnlyHint"] is True

    mcp_response = asyncio.run(handlers["honua_query_features"].call({"service_id": "p", "layer_id": 0, "limit": 99}))
    assert mcp_response["isError"] is False
    assert calls[-1][1]["limit"] == 5
    assert mcp_response["structuredContent"]["data"]["token"] == "[REDACTED]"
    assert mcp_response["structuredContent"]["metadata"]["redacted_fields"] == ["token"]


def test_an_object_that_is_not_a_server_is_refused() -> None:
    with pytest.raises(TypeError, match="Unsupported mcp_server"):
        register_mcp_tools(object(), default_tool_registry())


def test_descriptors_and_results_are_plain_mappings_without_the_mcp_package(monkeypatch: pytest.MonkeyPatch) -> None:
    hide_libraries(monkeypatch, "mcp")
    options = McpAdapterOptions(policy=_LIST_ONLY, executor=lambda _name, _arguments: {"services": []})
    handler = create_mcp_tool_handlers(default_tool_registry(), options=options)["honua_list_services"]
    payload = asyncio.run(handler.call({}))
    assert _build_mcp_tool_descriptor(handler) == handler.schema
    assert _to_native_call_result(payload) == payload


def test_prebuilt_tool_result_enforces_policy_and_async_offloads_sync() -> None:
    registry = default_tool_registry()
    policy = AgentSafetyPolicy(allowed_tools=frozenset({"honua_list_services"}), max_response_bytes=64)

    def _oversized_prebuilt(name: str, args: dict[str, Any]) -> ToolResult:
        return ToolResult(tool=name, ok=True, data={"blob": "x" * 200, "api_key": "secret"})

    handlers = create_mcp_tool_handlers(registry, options=McpAdapterOptions(policy=policy, executor=_oversized_prebuilt))
    blocked = asyncio.run(handlers["honua_list_services"].call({}))
    assert blocked["isError"] is True
    assert blocked["structuredContent"]["error"]["code"] == "agent.safety.response_too_large"

    def _blocking_sync(name: str, args: dict[str, Any]) -> dict[str, Any]:
        time.sleep(0.05)
        return {"ok": True}

    timer_fired = False

    async def _run_concurrent() -> None:
        nonlocal timer_fired
        async def _timer() -> None:
            nonlocal timer_fired
            await asyncio.sleep(0.01)
            timer_fired = True

        h = create_mcp_tool_handlers(
            registry,
            options=McpAdapterOptions(
                policy=AgentSafetyPolicy(allowed_tools=frozenset({"honua_list_services"})),
                executor=_blocking_sync,
            ),
        )
        t_task = asyncio.create_task(_timer())
        res = await h["honua_list_services"].call({})
        await t_task
        assert res["isError"] is False

    asyncio.run(_run_concurrent())
    assert timer_fired is True


def test_registry_executor_sync_paths() -> None:
    registry = default_tool_registry()
    with pytest.raises(RuntimeError, match="without a bound client or executor"):
        resolve_tool_source(registry, policy=_LIST_ONLY).invoke_sync("honua_list_services", {})

    async def _coroutine() -> dict[str, Any]:
        return {}

    resolved = resolve_tool_source(registry, policy=_LIST_ONLY, executor=lambda name, _arguments: {"tool": name})
    assert resolved.invoke_sync("honua_list_services", {}).data == {"tool": "honua_list_services"}
    returns_coroutine = resolve_tool_source(registry, policy=_LIST_ONLY, executor=lambda _name, _arguments: _coroutine())
    assert returns_coroutine.invoke_sync("honua_list_services", {}).ok is False


def test_registry_executor_async_and_error_paths() -> None:
    registry = default_tool_registry()
    assert create_mcp_tool_handlers(registry) == {}
    with pytest.raises(RuntimeError, match="without a bound client or executor"):
        asyncio.run(resolve_tool_source(registry).invoke_async("honua_list_services", {}))

    async def _async_exec(name: str, args: dict[str, Any]) -> ToolResult:
        return ToolResult(tool=name, ok=True, data={"args": dict(args)})

    resolved = resolve_tool_source(registry, policy=_LIST_ONLY, executor=_async_exec)
    assert resolved.is_async_native is True
    assert asyncio.run(resolved.invoke_async("honua_list_services", {})).data == {"args": {}}

    with pytest.raises(TypeError, match="Expected HonuaAgentToolkit"):
        create_mcp_tool_handlers("not-a-source")  # type: ignore[arg-type]

    def _failing_exec(name: str, args: dict[str, Any]) -> Any:
        raise ValueError("bad input")

    err_handlers = create_mcp_tool_handlers(registry, options=McpAdapterOptions(policy=_LIST_ONLY, executor=_failing_exec))
    err_payload = asyncio.run(err_handlers["honua_list_services"].call({}))
    assert err_payload["isError"] is True
    assert err_payload["structuredContent"]["ok"] is False


def test_executor_result_lists_every_masked_field() -> None:
    results = {
        "honua_list_services": ToolResult(
            tool="honua_list_services",
            ok=True,
            data={"token": "abc"},
            metadata={"redacted_fields": ["owner.password"], "url": "https://gis.example/x?token=abc"},
        ),
        "honua_list_scenes": ToolResult(tool="honua_list_scenes", ok=True, data={}, metadata=None),  # type: ignore[arg-type]
        "honua_portal_search": ToolResult(
            tool="honua_portal_search", ok=True, data={}, metadata={"redacted_fields": None}
        ),
    }
    options = McpAdapterOptions(executor=lambda name, _arguments: results[name])
    handlers = create_mcp_tool_handlers(default_tool_registry(), options=options)
    metadata = asyncio.run(handlers["honua_list_services"].call({}))["structuredContent"]["metadata"]
    assert metadata["redacted_fields"] == ["owner.password", "token", "metadata.url"]
    for tool, arguments in (("honua_list_scenes", {}), ("honua_portal_search", {"query": "parcels"})):
        assert asyncio.run(handlers[tool].call(arguments))["isError"] is False
