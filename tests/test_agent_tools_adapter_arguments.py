"""Every framework passes an agent's arguments on unchanged, so that the tool can refuse a wrong one."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

import pytest

from honua_sdk.agent_tools import AgentSafetyPolicy, default_tool_registry
from honua_sdk.agent_tools.adapters import (
    LangChainAdapterOptions,
    McpAdapterOptions,
    PydanticAiAdapterOptions,
    register_mcp_tools,
    to_langchain_tools,
    to_pydantic_ai_tools,
)

_QUERY = "honua_query_features"
_POLICY = AgentSafetyPolicy(allowed_tools=frozenset({_QUERY}))
_LAYER = {"service_id": "parcels", "layer_id": 0}

Executor = Callable[[str, Any], Any]
Call = Callable[[Executor, dict[str, Any]], dict[str, Any]]


def _call_langchain(executor: Executor, arguments: dict[str, Any]) -> dict[str, Any]:
    pytest.importorskip("langchain_core")
    options = LangChainAdapterOptions(policy=_POLICY, executor=executor)
    (tool,) = to_langchain_tools(default_tool_registry(), options=options)
    return json.loads(tool.invoke(arguments))


def _call_pydantic_ai(executor: Executor, arguments: dict[str, Any]) -> dict[str, Any]:
    pydantic_ai = pytest.importorskip("pydantic_ai")
    from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
    from pydantic_ai.models.function import FunctionModel

    def model(messages: list[Any], _info: Any) -> Any:
        is_answered = len(messages) > 1
        return ModelResponse(parts=[TextPart("done") if is_answered else ToolCallPart(_QUERY, arguments)])

    options = PydanticAiAdapterOptions(policy=_POLICY, executor=executor)
    tools = to_pydantic_ai_tools(default_tool_registry(), options=options)
    run = asyncio.run(pydantic_ai.Agent(FunctionModel(model), tools=tools).run("Query the parcels."))
    (content,) = [
        part.content for message in run.all_messages() for part in message.parts if part.part_kind == "tool-return"
    ]
    return dict(content)


def _call_mcp(server_kind: str) -> Call:
    def call(executor: Executor, arguments: dict[str, Any]) -> dict[str, Any]:
        session = pytest.importorskip("_mcp_session")
        server = getattr(session, server_kind)("honua")
        options = McpAdapterOptions(policy=_POLICY, executor=executor)
        register_mcp_tools(server, default_tool_registry(), options=options)
        result = session.exchange(server, lambda client: client.call_tool(_QUERY, arguments))
        assert result["isError"] is not result["structuredContent"]["ok"]
        return dict(result["structuredContent"])

    return call


@pytest.fixture(
    params=[_call_langchain, _call_pydantic_ai, _call_mcp("HighLevelServer"), _call_mcp("LowLevelServer")],
    ids=["langchain", "pydantic-ai", "mcp-high-level", "mcp-low-level"],
)
def call(request: pytest.FixtureRequest) -> Call:
    return request.param


@pytest.mark.parametrize(
    ("arguments", "explanation"),
    [
        ({**_LAYER, "filter": "a = 1"}, "Unknown argument 'filter'. Did you mean 'where'?"),
        ({**_LAYER, "filter": None}, "Unknown argument 'filter'. Did you mean 'where'?"),
        ({**_LAYER, "return_geometry": "false"}, "Argument 'return_geometry' must be of type boolean. Did you mean false?"),
        ({**_LAYER, "limit": "2"}, "Argument 'limit' must be of type integer. Did you mean 2?"),
        ({**_LAYER, "limit": 0}, "Argument 'limit' must be at least 1."),
        ({"layer_id": 0, "wher": "a = 1"}, "Argument 'service_id' is required. Unknown argument 'wher'."),
    ],
)
def test_a_wrong_argument_is_refused_before_the_tool_runs(call: Call, arguments: dict[str, Any], explanation: str) -> None:
    calls: list[Any] = []
    result = call(lambda _name, received: calls.append(received), arguments)
    assert result["ok"] is False
    assert result["error"]["code"] == "invalid_arguments"
    assert explanation in result["error"]["message"]
    assert calls == []


def test_valid_arguments_reach_the_tool_unchanged(call: Call) -> None:
    arguments = {**_LAYER, "where": "a = '1'", "out_fields": ["a", "b"], "return_geometry": True, "limit": 5}
    assert call(lambda _name, received: {"received": dict(received)}, arguments)["data"] == {"received": arguments}


def test_langchain_offers_the_model_the_published_schema() -> None:
    converted = pytest.importorskip("langchain_core.utils.function_calling").convert_to_openai_tool
    options = LangChainAdapterOptions(policy=_POLICY, executor=lambda _name, _arguments: {})
    (tool,) = to_langchain_tools(default_tool_registry(), options=options)
    offered = converted(tool)["function"]["parameters"]
    published = default_tool_registry().get(_QUERY).input_schema
    assert offered["required"] == published["required"]
    assert set(offered["properties"]) == set(published["properties"])
    for name, definition in published["properties"].items():
        assert definition.items() <= offered["properties"][name].items()


def test_langchain_refuses_an_incomplete_call_of_an_async_tool() -> None:
    pytest.importorskip("langchain_core")

    async def executor(_name: str, _arguments: Any) -> dict[str, Any]:
        raise AssertionError("The call must not reach the tool.")

    options = LangChainAdapterOptions(policy=_POLICY, executor=executor)
    (tool,) = to_langchain_tools(default_tool_registry(), options=options)
    refused = json.loads(asyncio.run(tool.ainvoke({"layer_id": 0})))
    assert "'service_id' is required." in refused["error"]["message"]
