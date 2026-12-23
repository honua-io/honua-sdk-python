"""Unit tests for the MCP server bridge and registry executor error paths."""

from __future__ import annotations

import asyncio
import importlib
import inspect
import sys
import time
from types import SimpleNamespace
from typing import Any

import pytest

from honua_sdk.agent_tools import AgentSafetyPolicy, ToolResult, default_tool_registry
from honua_sdk.agent_tools.adapters import (
    LangChainAdapterOptions,
    McpAdapterOptions,
    create_mcp_tool_handlers,
    register_mcp_tools,
    to_langchain_tools,
)


class _DuckStructuredTool:
    def __init__(self, **kwargs: Any) -> None:
        self.name = kwargs["name"]
        self.func = kwargs.get("func")
        self.coroutine = kwargs.get("coroutine")


def test_mcp_adapter_handlers_and_fastmcp_registration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "mcp.types", None)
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

    class _FakeFastMcpAdd:
        def __init__(self) -> None:
            self.registered: dict[str, Any] = {}

        def add_tool(self, fn: Any, *, name: str, description: str, **_options: Any) -> None:
            self.registered[name] = (fn, description)

    fast_add = _FakeFastMcpAdd()
    mounted = register_mcp_tools(fast_add, registry, options=McpAdapterOptions(policy=policy, executor=_exec))
    assert mounted == ("honua_query_features", "honua_list_services")
    query_sig = inspect.signature(fast_add.registered["honua_query_features"][0])
    assert "kwargs" not in query_sig.parameters
    assert query_sig.parameters["service_id"].default is inspect.Parameter.empty
    assert query_sig.parameters["layer_id"].default is inspect.Parameter.empty
    assert query_sig.parameters["where"].default is None
    assert asyncio.run(fast_add.registered["honua_list_services"][0]())["isError"] is False


def test_mcp_low_level_decorator_and_unsupported_servers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "mcp.types", None)
    registry = default_tool_registry()
    policy = AgentSafetyPolicy(allowed_tools=frozenset({"honua_list_services", "honua_query_features"}))
    opts = McpAdapterOptions(policy=policy, executor=lambda name, args: {"services": ["parcels"]})

    class _FakeLowLevelMcp:
        def __init__(self) -> None:
            self.list_fn: Any = None
            self.call_fn: Any = None

        def list_tools(self) -> Any:
            return lambda fn: setattr(self, "list_fn", fn) or fn

        def call_tool(self) -> Any:
            return lambda fn: setattr(self, "call_fn", fn) or fn

    low_level = _FakeLowLevelMcp()
    register_mcp_tools(low_level, registry, options=opts)
    assert len(asyncio.run(low_level.list_fn())) == 2
    assert asyncio.run(low_level.call_fn("honua_list_services", {}))["isError"] is False
    with pytest.raises(KeyError, match="Unknown Honua MCP tool"):
        asyncio.run(low_level.call_fn("missing_tool", {}))

    class _FakeDecoratorMcp:
        def __init__(self) -> None:
            self.registered: dict[str, Any] = {}

        def tool(self, *, name: str, description: str, **_options: Any) -> Any:
            return lambda fn: self.registered.__setitem__(name, (fn, description)) or fn

    dec_server = _FakeDecoratorMcp()
    register_mcp_tools(dec_server, registry, options=opts)
    assert set(dec_server.registered) == {"honua_query_features", "honua_list_services"}

    with pytest.raises(TypeError, match="Unsupported mcp_server"):
        register_mcp_tools(object(), registry)


def test_mcp_types_descriptor_and_native_call_result_bridge(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = importlib.import_module
    fake_mcp_types = type(
        "_FakeMcpTypes",
        (),
        {
            "Tool": staticmethod(lambda **kw: {"mcp_tool": kw}),
            "TextContent": staticmethod(lambda **kw: {"text_content": kw}),
            "CallToolResult": staticmethod(lambda **kw: {"native_result": kw}),
        },
    )

    def _mock_import(name: str, package: str | None = None) -> Any:
        return fake_mcp_types if name == "mcp.types" else real_import(name, package)

    monkeypatch.setattr(importlib, "import_module", _mock_import)
    registry = default_tool_registry()
    policy = AgentSafetyPolicy(allowed_tools=frozenset({"honua_query_features"}))

    class _LowLevel:
        def __init__(self) -> None:
            self.list_fn: Any = None
            self.call_fn: Any = None

        def list_tools(self) -> Any:
            return lambda fn: setattr(self, "list_fn", fn) or fn

        def call_tool(self) -> Any:
            return lambda fn: setattr(self, "call_fn", fn) or fn

    def _boom(name: str, args: dict[str, Any]) -> Any:
        raise ValueError("invalid layer")

    srv = _LowLevel()
    register_mcp_tools(srv, registry, options=McpAdapterOptions(policy=policy, executor=_boom))
    descriptors = asyncio.run(srv.list_fn())
    assert descriptors[0]["mcp_tool"]["name"] == "honua_query_features"
    native_err = asyncio.run(srv.call_fn("honua_query_features", {"service_id": "s", "layer_id": 0}))
    assert native_err["native_result"]["isError"] is True
    assert native_err["native_result"]["structuredContent"]["ok"] is False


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
    policy = AgentSafetyPolicy(allowed_tools=frozenset({"honua_list_services"}))

    lc_no_exec = to_langchain_tools(registry, options=LangChainAdapterOptions(policy=policy, tool_cls=_DuckStructuredTool))
    with pytest.raises(RuntimeError, match="without a bound client or executor"):
        lc_no_exec[0].func()

    lc_sync = to_langchain_tools(
        registry,
        options=LangChainAdapterOptions(
            policy=policy,
            executor=lambda name, args: {"tool": name, "args": dict(args)},
            tool_cls=_DuckStructuredTool,
            output_format="dict",
        ),
    )
    assert lc_sync[0].func()["ok"] is True

    def _sync_returns_coro(name: str, args: dict[str, Any]) -> Any:
        async def _inner() -> dict[str, Any]:
            return {}

        return _inner()

    lc_coro_err = to_langchain_tools(
        registry,
        options=LangChainAdapterOptions(
            policy=policy,
            executor=_sync_returns_coro,
            tool_cls=_DuckStructuredTool,
            output_format="dict",
        ),
    )
    assert lc_coro_err[0].func()["ok"] is False


def test_registry_executor_async_and_error_paths() -> None:
    registry = default_tool_registry()
    policy = AgentSafetyPolicy(allowed_tools=frozenset({"honua_list_services"}))

    handlers = create_mcp_tool_handlers(registry)
    with pytest.raises(RuntimeError, match="without a bound client or executor"):
        asyncio.run(handlers["honua_list_services"].call({}))

    async def _async_exec(name: str, args: dict[str, Any]) -> ToolResult:
        return ToolResult(tool=name, ok=True, data={"args": dict(args)})

    lc_async = to_langchain_tools(
        registry,
        options=LangChainAdapterOptions(
            policy=policy,
            executor=_async_exec,
            tool_cls=_DuckStructuredTool,
            output_format="dict",
        ),
    )
    assert lc_async[0].func is None
    assert asyncio.run(lc_async[0].coroutine())["ok"] is True

    with pytest.raises(TypeError, match="Expected HonuaAgentToolkit"):
        create_mcp_tool_handlers("not-a-source")  # type: ignore[arg-type]

    def _failing_exec(name: str, args: dict[str, Any]) -> Any:
        raise ValueError("bad input")

    err_handlers = create_mcp_tool_handlers(registry, options=McpAdapterOptions(policy=policy, executor=_failing_exec))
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
    for tool in ("honua_list_scenes", "honua_portal_search"):
        assert asyncio.run(handlers[tool].call({}))["isError"] is False


class _PlainServer:
    """Accept only what its ``add_tool`` declares."""

    def __init__(self) -> None:
        self.registered: dict[str, Any] = {}

    def add_tool(self, fn: Any, *, name: str, description: str) -> None:
        self.registered[name] = (fn, description)


class _TitledServer(_PlainServer):
    def add_tool(self, fn: Any, *, name: str, title: str) -> None:  # type: ignore[override]
        self.registered[name] = (fn, title)


class _PlainDecoratorServer:
    def __init__(self) -> None:
        self.registered: dict[str, Any] = {}

    def tool(self, *, name: str, description: str) -> Any:
        return lambda fn: self.registered.setdefault(name, (fn, description))


class _PositionalTitleServer(_PlainServer):
    def add_tool(self, fn: Any, title: str = "", /, *, name: str) -> None:  # type: ignore[override]
        self.registered[name] = (fn, title)


def test_name_clash_is_refused_on_a_server_with_only_a_tool_decorator() -> None:
    server = _PlainDecoratorServer()
    server._tool_manager = SimpleNamespace(get_tool={"honua_list_scenes": object()}.get)  # type: ignore[attr-defined]
    with pytest.raises(ValueError, match="honua_list_scenes"):
        register_mcp_tools(server, default_tool_registry())
    assert server.registered == {}


class _NameInferringServer(_PlainServer):
    def add_tool(self, fn: Any, *, title: str, description: str) -> None:  # type: ignore[override]
        self.registered[fn.__name__] = (fn, title, description)


class _OpenServer(_PlainServer):
    def add_tool(self, fn: Any, **options: Any) -> None:
        self.registered[options["name"]] = options


@pytest.mark.parametrize(
    ("server_type", "omitted_hints"),
    [
        (_PlainServer, ("title", "readOnlyHint", "destructiveHint")),
        (_PlainDecoratorServer, ("title", "readOnlyHint", "destructiveHint")),
        (_TitledServer, ("description", "readOnlyHint", "destructiveHint")),
        (_PositionalTitleServer, ("title", "description", "readOnlyHint", "destructiveHint")),
        (_NameInferringServer, ("readOnlyHint", "destructiveHint")),
        (_OpenServer, ()),
    ],
)
def test_registration_adapts_to_the_server_and_reports_omitted_hints(
    server_type: Any, omitted_hints: tuple[str, ...]
) -> None:
    server = server_type()
    registration = register_mcp_tools(server, default_tool_registry())
    permitted = tuple(tool.name for tool in default_tool_registry().list_tools(AgentSafetyPolicy()))
    assert tuple(server.registered) == registration == permitted
    assert registration.omitted_hints == omitted_hints
