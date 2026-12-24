"""Converting a toolkit for an agent framework keeps the scope its operator chose."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest

from _process_requests import BUFFER_INPUTS
from honua_admin.raw import RawAdminClient, RawClientOptions
from honua_sdk import HonuaClient
from honua_sdk.agent_tools import (
    AdminToolFilter,
    AgentSafetyPolicy,
    ConfirmationRequest,
    HonuaAgentToolkit,
    ToolkitOptions,
    ToolRegistry,
    default_tool_registry,
)
from honua_sdk.agent_tools.adapters import (
    LangChainAdapterOptions,
    McpAdapterOptions,
    PydanticAiAdapterOptions,
    build_pydantic_ai_tool_definitions,
    create_mcp_tool_handlers,
    to_langchain_tools,
)
from honua_sdk.agent_tools.adapters._common import resolve_tool_source

_BASE_URL = "https://gis.example.com"
_ALLOWED_TOOL = "honua_admin_search_coordinate_systems_v1"
_ToolCall = Callable[..., dict[str, Any]]
_Converter = Callable[[HonuaAgentToolkit, AgentSafetyPolicy | None], dict[str, _ToolCall]]


def _langchain(toolkit: HonuaAgentToolkit, policy: AgentSafetyPolicy | None) -> dict[str, _ToolCall]:
    pytest.importorskip("langchain_core")
    options = LangChainAdapterOptions(policy=policy, output_format="dict")
    return {
        tool.name: lambda tool=tool, **arguments: tool.invoke(arguments)
        for tool in to_langchain_tools(toolkit, options=options)
    }


def _pydantic_ai(toolkit: HonuaAgentToolkit, policy: AgentSafetyPolicy | None) -> dict[str, _ToolCall]:
    definitions = build_pydantic_ai_tool_definitions(toolkit, options=PydanticAiAdapterOptions(policy=policy))
    return {
        definition.name: lambda handler=definition.handler, **arguments: asyncio.run(handler(**arguments))
        for definition in definitions
    }


def _mcp(toolkit: HonuaAgentToolkit, policy: AgentSafetyPolicy | None) -> dict[str, _ToolCall]:
    handlers = create_mcp_tool_handlers(toolkit, options=McpAdapterOptions(policy=policy))
    return {
        name: lambda call=handler.call, **arguments: asyncio.run(call(arguments))["structuredContent"]
        for name, handler in handlers.items()
    }


_every_adapter = pytest.mark.parametrize("convert", [_langchain, _pydantic_ai, _mcp], ids=lambda c: c.__name__.lstrip("_"))


class _Server:
    def __init__(self) -> None:
        self.requests: list[tuple[str, str]] = []

    def respond(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((request.method, request.url.path))
        return httpx.Response(200, json={"services": []})


@pytest.fixture
def server() -> _Server:
    return _Server()


@pytest.fixture
def make_toolkit(server: _Server) -> Iterator[Callable[..., HonuaAgentToolkit]]:
    transport = httpx.MockTransport(server.respond)
    with (
        HonuaClient(_BASE_URL, transport=transport) as client,
        RawAdminClient(_BASE_URL, options=RawClientOptions(transport=transport)) as admin_client,
    ):

        def _make(
            policy: AgentSafetyPolicy | None = None,
            *,
            registry: ToolRegistry | None = None,
            admin_filter: AdminToolFilter | None = None,
        ) -> HonuaAgentToolkit:
            scope = admin_filter or AdminToolFilter(operation_ids=frozenset({"SearchCoordinateSystemsV1"}))
            return HonuaAgentToolkit(
                client,
                ToolkitOptions(
                    policy=policy or AgentSafetyPolicy(), registry=registry, admin_client=admin_client, admin_filter=scope
                ),
            )

        yield _make


@_every_adapter
def test_repeated_conversions_keep_the_toolkit_scope(
    convert: _Converter, make_toolkit: Callable[..., HonuaAgentToolkit]
) -> None:
    toolkit = make_toolkit()
    allowed = [spec.name for spec in toolkit.list_tools()]
    permissive = AgentSafetyPolicy(allow_mutations=True, require_confirmation_for_mutations=False)

    for policy in (None, AgentSafetyPolicy(), permissive, permissive):
        assert list(convert(toolkit, policy)) == allowed
    assert [spec.name for spec in toolkit.registry.list_tools()] == [*_core_tool_names(), _ALLOWED_TOOL]


def _core_tool_names() -> list[str]:
    return [spec.name for spec in default_tool_registry().list_tools()]


@_every_adapter
@pytest.mark.parametrize("prefix", ["honua_admin_", "gis_ops_"])
def test_admin_tool_runs_after_conversion(
    convert: _Converter, prefix: str, make_toolkit: Callable[..., HonuaAgentToolkit]
) -> None:
    scope = AdminToolFilter(operation_ids=frozenset({"SearchCoordinateSystemsV1"}), tool_prefix=prefix)
    tools = convert(make_toolkit(admin_filter=scope), AgentSafetyPolicy(max_features=5))
    assert tools[f"{prefix}search_coordinate_systems_v1"]()["ok"] is True


def test_operation_outside_the_scope_is_an_unknown_tool(
    make_toolkit: Callable[..., HonuaAgentToolkit], server: _Server
) -> None:
    toolkit = make_toolkit(AgentSafetyPolicy(allow_mutations=True, require_confirmation_for_mutations=False))
    policy = AgentSafetyPolicy(allow_mutations=True, confirmation_callback=lambda _request: True)
    for _ in range(2):
        resolved = resolve_tool_source(toolkit, policy=policy)
        for tool in ("honua_admin_list_services", "honua_admin_delete_service"):
            result = resolved.invoke_sync(tool, {})
            assert result.error is not None and result.error.code == "unknown_tool"
    assert server.requests == []


def test_admin_tools_are_not_added_to_the_callers_registry(make_toolkit: Callable[..., HonuaAgentToolkit]) -> None:
    registry = default_tool_registry()
    toolkit = make_toolkit(registry=registry)
    resolve_tool_source(toolkit, policy=AgentSafetyPolicy())
    assert [spec.name for spec in registry.list_tools()] == _core_tool_names()
    assert toolkit.registry.has(_ALLOWED_TOOL)


@pytest.mark.parametrize(
    ("operator", "adapter"),
    [
        (
            AgentSafetyPolicy(allowed_tools=frozenset({"honua_list_services"})),
            AgentSafetyPolicy(allowed_tools=frozenset({"honua_list_services", "honua_query_features"})),
        ),
        (
            AgentSafetyPolicy(denied_tools=frozenset(set(_core_tool_names()) - {"honua_list_services"} | {_ALLOWED_TOOL})),
            AgentSafetyPolicy(allow_mutations=True),
        ),
        (AgentSafetyPolicy(), AgentSafetyPolicy(allowed_tools=frozenset({"honua_list_services"}))),
    ],
    ids=["allowlist", "denylist", "adapter narrows"],
)
def test_tools_must_be_permitted_by_both_policies(
    operator: AgentSafetyPolicy, adapter: AgentSafetyPolicy, make_toolkit: Callable[..., HonuaAgentToolkit]
) -> None:
    resolved = resolve_tool_source(make_toolkit(operator), policy=adapter)
    assert [spec.name for spec in resolved.specs] == ["honua_list_services"]
    refused = resolved.invoke_sync("honua_query_features", {"service_id": "parcels", "layer_id": 0})
    assert refused.error is not None and refused.error.kind == "safety"


def test_row_and_byte_limits_take_the_smaller_value(make_toolkit: Callable[..., HonuaAgentToolkit]) -> None:
    toolkit = make_toolkit(AgentSafetyPolicy(max_features=10, max_response_bytes=500))
    policy = resolve_tool_source(toolkit, policy=AgentSafetyPolicy(max_features=99, max_response_bytes=50)).policy
    assert (policy.max_features, policy.max_response_bytes) == (10, 50)


@pytest.mark.parametrize(
    ("operator", "adapter", "expected_requests"),
    [
        (AgentSafetyPolicy(), AgentSafetyPolicy(allow_private_networks=True), 0),
        (AgentSafetyPolicy(), AgentSafetyPolicy(allowed_origins=frozenset({"http://127.0.0.1:8080"})), 0),
        (AgentSafetyPolicy(allow_private_networks=True), AgentSafetyPolicy(), 0),
        (AgentSafetyPolicy(allow_private_networks=True), AgentSafetyPolicy(allow_private_networks=True), 1),
    ],
)
def test_origin_must_be_permitted_by_both_policies(
    operator: AgentSafetyPolicy, adapter: AgentSafetyPolicy, expected_requests: int
) -> None:
    server = _Server()
    with HonuaClient("http://127.0.0.1:8080", transport=httpx.MockTransport(server.respond)) as client:
        toolkit = HonuaAgentToolkit(client, ToolkitOptions(policy=operator))
        result = resolve_tool_source(toolkit, policy=adapter).invoke_sync("honua_list_services", {})
    assert (result.ok, len(server.requests)) == (expected_requests == 1, expected_requests)


class _Gate:
    def __init__(self, *, answer: bool) -> None:
        self.answer = answer
        self.asked = 0

    def __call__(self, request: ConfirmationRequest) -> bool:
        self.asked += 1
        return self.answer


def _confirm(gate: _Gate | None = None, token: str | None = None) -> AgentSafetyPolicy:
    return AgentSafetyPolicy(allow_mutations=True, confirmation_callback=gate, confirmation_token=token)


_NO_CONFIRMATION = AgentSafetyPolicy(allow_mutations=True, require_confirmation_for_mutations=False)


@pytest.mark.parametrize(
    ("policies", "token", "expected_error"),
    [
        ((_confirm(_Gate(answer=False)), _confirm(_Gate(answer=True))), None, "safety"),
        ((_confirm(_Gate(answer=True)), _confirm(_Gate(answer=False))), None, "safety"),
        ((_confirm(_Gate(answer=True)), _confirm(_Gate(answer=True))), None, None),
        ((_confirm(_Gate(answer=False)), _NO_CONFIRMATION), None, "safety"),
        ((_NO_CONFIRMATION, _confirm(_Gate(answer=False))), None, "safety"),
        ((_NO_CONFIRMATION, _NO_CONFIRMATION), None, None),
        ((_confirm(), _confirm(_Gate(answer=True))), None, "safety"),
        ((_confirm(_Gate(answer=True)), _confirm()), None, None),
        ((_confirm(token="ok"), _confirm(_Gate(answer=True))), "ok", None),
        ((_confirm(token="ok"), _confirm(_Gate(answer=True))), "wrong", "safety"),
        ((_confirm(_Gate(answer=True)), AgentSafetyPolicy()), None, "safety"),
        ((AgentSafetyPolicy(), _NO_CONFIRMATION), None, "safety"),
    ],
)
def test_mutation_needs_every_confirmation(
    policies: tuple[AgentSafetyPolicy, AgentSafetyPolicy], token: str | None, expected_error: str | None
) -> None:
    operator, adapter = policies
    transport = httpx.MockTransport(lambda _request: httpx.Response(200, json={"jobID": "job-1", "status": "successful"}))
    with HonuaClient(_BASE_URL, transport=transport) as client:
        toolkit = HonuaAgentToolkit(client, ToolkitOptions(policy=operator))
        result = resolve_tool_source(toolkit, policy=adapter).invoke_sync(
            "honua_gp_execute", {"process_id": "geometry.buffer", "inputs": BUFFER_INPUTS, "confirmation_token": token}
        )
    assert (result.error.kind if result.error else None) == expected_error


def test_the_same_confirmation_callback_is_asked_once(make_toolkit: Callable[..., HonuaAgentToolkit]) -> None:
    gate = _Gate(answer=False)
    resolved = resolve_tool_source(make_toolkit(_confirm(gate)), policy=_confirm(gate, token="unused"))
    assert resolved.invoke_sync("honua_gp_execute", {"process_id": "p", "inputs": {}}).ok is False
    assert gate.asked == 1
