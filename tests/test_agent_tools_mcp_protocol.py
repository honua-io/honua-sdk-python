"""What an MCP client sees, with the installed ``mcp`` package on both ends of the connection."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any

import pytest

from _mcp_session import HighLevelServer, LowLevelServer, exchange

from honua_sdk.agent_tools import AgentSafetyPolicy, ToolEffect, ToolRegistry, ToolSpec, default_tool_registry
from honua_sdk.agent_tools.adapters import McpAdapterOptions, register_mcp_tools

_EXECUTE = "honua_gp_execute"
_LIST = "honua_list_services"


async def _succeed_unless_geoprocessing(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if name == _EXECUTE:
        raise ValueError("process is not available")
    return {"tool": name, "arguments": arguments}


@pytest.fixture(params=[HighLevelServer, LowLevelServer], ids=["high-level", "low-level"])
def ask(request: pytest.FixtureRequest) -> Callable[[Callable[[Any], Awaitable[Any]]], dict[str, Any]]:
    server = request.param("honua")
    policy = AgentSafetyPolicy(allow_mutations=True, confirmation_callback=lambda _request: True)
    register_mcp_tools(
        server,
        default_tool_registry(),
        options=McpAdapterOptions(policy=policy, executor=_succeed_unless_geoprocessing),
    )

    return lambda question: exchange(server, question)


def test_client_lists_every_tool_with_its_schema_title_and_hints(ask: Any) -> None:
    listed = {tool["name"]: tool for tool in ask(lambda session: session.list_tools())["tools"]}
    published = {
        name: {key: tool[key] for key in ("name", "title", "description", "inputSchema", "annotations")}
        for name, tool in listed.items()
    }
    assert published == {spec["name"]: spec for spec in default_tool_registry().to_mcp_tools()}
    assert published[_EXECUTE]["annotations"] == {"readOnlyHint": False, "destructiveHint": True}
    assert published[_LIST]["annotations"] == {"readOnlyHint": True, "destructiveHint": False}


def test_failed_call_is_an_error_result(ask: Any) -> None:
    result = ask(lambda session: session.call_tool(_EXECUTE, {"process_id": "geometry.buffer", "inputs": {}}))
    assert result["isError"] is True
    assert result["structuredContent"]["ok"] is False
    assert "process is not available" in result["content"][0]["text"]


def test_successful_call_returns_the_tool_result(ask: Any) -> None:
    arguments = {"service_id": "parcels", "layer_id": 0}
    result = ask(lambda session: session.call_tool("honua_query_features", arguments))
    assert result["isError"] is False
    assert result["structuredContent"]["data"] == {"tool": "honua_query_features", "arguments": arguments}


def test_unknown_tool_is_an_error_result(ask: Any) -> None:
    assert ask(lambda session: session.call_tool("honua_missing", {}))["isError"] is True


@pytest.mark.parametrize("server_type", [HighLevelServer, LowLevelServer], ids=["high-level", "low-level"])
def test_every_advertised_argument_reaches_the_call_under_its_own_name(server_type: Any) -> None:
    arguments: dict[str, Any] = {
        "feature-id": "a-1",
        "feature_id": "a_1",
        "x.y z": 2,
        "class": "road",
        "_internal": True,
        "schema": "public",
        "model_config": "m",
        "1st": [1, 2],
        "untyped": {"a": 1},
        "aliased_argument_0": "own name",
    }
    types = {str: "string", int: "integer", bool: "boolean", list: "array"}
    properties: dict[str, Any] = {name: {"type": types.get(type(value), "object")} for name, value in arguments.items()}
    properties["untyped"] = True
    spec = ToolSpec(
        name="custom_lookup",
        title="Look up",
        description="Look up a feature.",
        effect=ToolEffect.READ,
        input_schema={"type": "object", "properties": properties, "required": ["feature-id", "class"]},
    )
    server = server_type("honua")
    options = McpAdapterOptions(executor=lambda _name, received: {"received": received})
    register_mcp_tools(server, ToolRegistry([spec]), options=options)

    for sent in (arguments, {"feature-id": "a-1", "class": "road"}):
        result = exchange(server, lambda session, sent=sent: session.call_tool(spec.name, sent))
        assert result["structuredContent"]["data"] == {"received": sent}


def test_name_clash_is_refused_and_leaves_the_server_unchanged() -> None:
    server = HighLevelServer("honua")

    def _own_tool(town: str) -> str:
        return f"own {town}"

    server.add_tool(_own_tool, name="honua_list_scenes")
    before = exchange(server, lambda session: session.list_tools())
    options = McpAdapterOptions(executor=_succeed_unless_geoprocessing)
    with pytest.raises(ValueError, match="honua_list_scenes"):
        register_mcp_tools(server, default_tool_registry(), options=options)
    assert exchange(server, lambda session: session.list_tools()) == before
    result = exchange(server, lambda session: session.call_tool("honua_list_scenes", {"town": "Hilo"}))
    assert result["content"][0]["text"] == "own Hilo"


def test_real_servers_carry_every_hint() -> None:
    registration = register_mcp_tools(HighLevelServer("honua"), default_tool_registry())
    assert registration.omitted_hints == ()


def _offers(server: Any) -> dict[str, dict[str, Any]]:
    return {tool["name"]: tool for tool in exchange(server, lambda session: session.list_tools())["tools"]}


@pytest.mark.parametrize("server_type", [HighLevelServer, LowLevelServer], ids=["high-level", "low-level"])
def test_a_client_sees_and_calls_only_what_the_policy_permits(server_type: Any) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    def executor(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append((name, dict(arguments)))
        return {"services": ["parcels"], "token": "must-redact"}

    policy = AgentSafetyPolicy(allowed_tools=frozenset({_LIST, "honua_query_features"}), max_features=5)
    server = server_type("honua")
    options = McpAdapterOptions(policy=policy, executor=executor)
    assert register_mcp_tools(server, default_tool_registry(), options=options) == ("honua_query_features", _LIST)
    assert set(_offers(server)) == {"honua_query_features", _LIST}

    arguments = {"service_id": "parcels", "layer_id": 0, "limit": 99}
    result = exchange(server, lambda session: session.call_tool("honua_query_features", arguments))
    assert calls == [("honua_query_features", arguments | {"limit": 5})]
    assert result["structuredContent"]["data"]["token"] == "[REDACTED]"
    assert result["structuredContent"]["metadata"]["redacted_fields"] == ["token"]
    assert exchange(server, lambda session: session.call_tool(_EXECUTE, {}))["isError"] is True


def test_a_missing_required_argument_never_reaches_the_call() -> None:
    calls: list[str] = []
    server = HighLevelServer("honua")
    options = McpAdapterOptions(executor=lambda name, _arguments: calls.append(name))
    register_mcp_tools(server, default_tool_registry(), options=options)
    result = exchange(server, lambda session: session.call_tool("honua_query_features", {"layer_id": 0}))
    assert (result["isError"], calls) == (True, [])


class _DescribedServer(HighLevelServer):
    """An application's own server whose ``add_tool`` passes on a name and a description only."""

    def add_tool(self, fn: Any, *, name: str, description: str) -> None:  # type: ignore[override]
        super().add_tool(fn, name=name, description=description)


class _TitledServer(HighLevelServer):
    def add_tool(self, fn: Any, *, name: str, title: str) -> None:  # type: ignore[override]
        super().add_tool(fn, name=name, title=title)


class _PositionalTitleServer(HighLevelServer):
    def add_tool(self, fn: Any, title: str = "", /, *, name: str) -> None:  # type: ignore[override]
        super().add_tool(fn, name=name)


class _NameInferringServer(HighLevelServer):
    def add_tool(self, fn: Any, *, title: str, description: str) -> None:  # type: ignore[override]
        super().add_tool(fn, title=title, description=description)


class _OpenServer(HighLevelServer):
    def add_tool(self, fn: Any, **options: Any) -> None:
        super().add_tool(fn, **options)


@pytest.mark.parametrize(
    ("server_type", "omitted_hints"),
    [
        (_DescribedServer, ("title", "readOnlyHint", "destructiveHint")),
        (_TitledServer, ("description", "readOnlyHint", "destructiveHint")),
        (_PositionalTitleServer, ("title", "description", "readOnlyHint", "destructiveHint")),
        (_NameInferringServer, ("readOnlyHint", "destructiveHint")),
        (_OpenServer, ()),
    ],
)
def test_registration_adapts_to_the_server_and_reports_omitted_hints(
    server_type: Any, omitted_hints: tuple[str, ...]
) -> None:
    server = server_type("honua")
    registration = register_mcp_tools(server, default_tool_registry())
    permitted = tuple(tool.name for tool in default_tool_registry().list_tools(AgentSafetyPolicy()))
    offers = _offers(server)
    assert tuple(offers) == registration == permitted
    assert registration.omitted_hints == omitted_hints
    hints = {"readOnlyHint", "destructiveHint"}
    assert (hints <= set(offers[_LIST].get("annotations", {}))) == (not hints & set(omitted_hints))


def _decorator_only(server: Any) -> Any:
    """Offer only the ``tool`` decorator of a real server."""

    def tool(*, name: str, description: str) -> Any:
        return server.tool(name=name, description=description)

    return SimpleNamespace(tool=tool, _tool_manager=getattr(server, "_tool_manager", None))


def test_tools_are_registered_through_a_decorator() -> None:
    server = HighLevelServer("honua")
    options = McpAdapterOptions(executor=_succeed_unless_geoprocessing)
    registration = register_mcp_tools(_decorator_only(server), default_tool_registry(), options=options)
    assert tuple(_offers(server)) == registration
    assert registration.omitted_hints == ("title", "readOnlyHint", "destructiveHint")
    assert exchange(server, lambda session: session.call_tool(_LIST, {}))["isError"] is False


def test_name_clash_is_refused_on_a_server_with_only_a_tool_decorator() -> None:
    server = HighLevelServer("honua")
    server.add_tool(lambda: "own", name="honua_list_scenes")
    with pytest.raises(ValueError, match="honua_list_scenes"):
        register_mcp_tools(_decorator_only(server), default_tool_registry())
    assert list(_offers(server)) == ["honua_list_scenes"]
