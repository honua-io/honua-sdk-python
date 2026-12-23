"""Unit tests for LangChain and PydanticAI agent tool adapters."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest

from _optional_libraries import hide_libraries

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.agent_tools import (
    AgentSafetyPolicy,
    HonuaAgentToolkit,
    ToolEffect,
    ToolkitOptions,
    ToolRegistry,
    ToolSpec,
    default_tool_registry,
)
from honua_sdk.agent_tools.adapters import (
    LangChainAdapterOptions,
    PydanticAiAdapterOptions,
    build_pydantic_ai_tool_definitions,
    to_langchain_tools,
    to_pydantic_ai_tools,
)
from honua_sdk.agent_tools.adapters.langchain import _build_args_schema


def _mock_transport() -> httpx.MockTransport:
    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/rest/services"):
            return httpx.Response(
                200,
                json={"services": [{"name": "parcels", "type": "FeatureServer"}], "api_key": "secret-leak"},
            )
        if request.url.path.endswith("/query"):
            count = int(request.url.params.get("resultRecordCount", "10"))
            return httpx.Response(
                200,
                json={"features": [{"attributes": {"OBJECTID": idx}} for idx in range(count)]},
            )
        return httpx.Response(404, json={"error": {"message": "not found"}})

    return httpx.MockTransport(_handler)


_LIST_ONLY = AgentSafetyPolicy(allowed_tools=frozenset({"honua_list_services"}))


def test_langchain_adapter_missing_dep_raises_install_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    hide_libraries(monkeypatch, "langchain_core")
    with pytest.raises(ImportError, match="pip install langchain-core"):
        to_langchain_tools(default_tool_registry())


def test_langchain_tools_enforce_the_policy_when_invoked() -> None:
    structured_tool = pytest.importorskip("langchain_core.tools").StructuredTool
    policy = AgentSafetyPolicy(
        allowed_tools=frozenset({"honua_list_services", "honua_query_features"}),
        max_features=3,
    )
    with HonuaClient("https://gis.example.com", transport=_mock_transport(), follow_redirects=False) as client:
        tools = to_langchain_tools(client, options=LangChainAdapterOptions(policy=policy, output_format="json"))
        assert [tool.name for tool in tools] == ["honua_query_features", "honua_list_services"]
        assert all(isinstance(tool, structured_tool) for tool in tools)
        query_tool, list_tool = tools
        assert list_tool.metadata["honua_effect"] == "read"
        assert list_tool.metadata["honua_mutating"] is False
        assert "properties" in list_tool.metadata["input_schema"]

        payload = json.loads(list_tool.invoke({}))
        assert payload["ok"] is True
        assert payload["data"]["api_key"] == "[REDACTED]"
        assert payload["metadata"]["redacted_fields"] == ["api_key"]

        clamped = json.loads(query_tool.invoke({"service_id": "parcels", "layer_id": 0, "limit": 50, "where": None}))
        assert clamped["ok"] is True
        assert len(clamped["data"]["features"]) == 3
        assert json.loads(asyncio.run(list_tool.ainvoke({})))["ok"] is True
        refused = json.loads(query_tool.invoke({"layer_id": 0}))
        assert refused["error"]["code"] == "invalid_arguments"
        assert "'service_id' is required" in refused["error"]["message"]


def test_langchain_tools_of_an_async_client_and_a_custom_factory() -> None:
    structured_tool = pytest.importorskip("langchain_core.tools").StructuredTool

    async def _run() -> None:
        async with AsyncHonuaClient("https://gis.example.com", transport=_mock_transport(), follow_redirects=False) as client:
            options = LangChainAdapterOptions(
                policy=_LIST_ONLY, tool_cls=lambda **fields: structured_tool(**fields), output_format="dict"
            )
            (tool,) = to_langchain_tools(client, options=options)
            assert tool.func is None
            assert (await tool.ainvoke({}))["ok"] is True

    asyncio.run(_run())


def test_langchain_arguments_keep_nested_objects_and_limits() -> None:
    pytest.importorskip("langchain_core")
    calls: list[dict[str, Any]] = []
    path_params = {
        "type": "object",
        "properties": {"zoneId": {"type": "integer", "minimum": 1, "description": "Zone ID"}},
        "required": ["zoneId"],
    }
    spec = ToolSpec(
        name="honua_admin_get_zone",
        title="Get zone",
        description="Get alert zone",
        effect=ToolEffect.READ,
        input_schema={
            "type": "object",
            "properties": {"path_params": path_params, "tags": {"type": "array", "items": {"type": "string"}}},
            "required": ["path_params"],
        },
    )

    def executor(_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append(arguments)
        return {}

    (tool,) = to_langchain_tools(ToolRegistry((spec,)), options=LangChainAdapterOptions(executor=executor))
    assert tool.args_schema.__name__ == "HonuaAdminGetZoneArgs"
    published = tool.args_schema.model_json_schema()["properties"]["path_params"]
    assert path_params.items() <= published.items()
    tool.invoke({"path_params": {"zoneId": 7}, "tags": ["a"]})
    tool.invoke({"path_params": {"zoneId": 7}})
    assert calls == [{"path_params": {"zoneId": 7}, "tags": ["a"]}, {"path_params": {"zoneId": 7}}]
    refused = json.loads(tool.invoke({"path_params": {"zoneId": 0}}))
    assert "'path_params.zoneId' must be at least 1" in refused["error"]["message"]
    assert len(calls) == 2


def test_langchain_argument_schema_is_json_schema_without_pydantic(monkeypatch: pytest.MonkeyPatch) -> None:
    hide_libraries(monkeypatch, "pydantic")
    spec = default_tool_registry().list_tools()[0]
    assert _build_args_schema(spec) == dict(spec.input_schema)


def test_pydantic_ai_adapter_missing_dep_raises_install_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    hide_libraries(monkeypatch, "pydantic_ai")
    with pytest.raises(ImportError, match="pip install pydantic-ai"):
        to_pydantic_ai_tools(default_tool_registry())


def test_pydantic_ai_definitions_need_no_framework() -> None:
    with HonuaClient("https://gis.example.com", transport=_mock_transport(), follow_redirects=False) as client:
        toolkit = HonuaAgentToolkit(client, ToolkitOptions(policy=AgentSafetyPolicy()))
        definitions = {definition.name: definition for definition in build_pydantic_ai_tool_definitions(toolkit)}
        assert "honua_gp_execute" not in definitions
        assert asyncio.run(definitions["honua_list_services"].handler())["ok"] is True


@pytest.mark.parametrize("factory", ["Tool", "custom"])
def test_a_pydantic_ai_agent_calls_the_tools(factory: str) -> None:
    pydantic_ai = pytest.importorskip("pydantic_ai")
    test_model = pytest.importorskip("pydantic_ai.models.test").TestModel

    def without_parameters(function: Any, *, takes_ctx: bool, **fields: Any) -> Any:
        assert takes_ctx is False
        return pydantic_ai.Tool.from_schema(function, json_schema={"type": "object", "properties": {}}, **fields)

    tool_cls = without_parameters if factory == "custom" else None
    with HonuaClient("https://gis.example.com", transport=_mock_transport(), follow_redirects=False) as client:
        toolkit = HonuaAgentToolkit(client, ToolkitOptions(policy=AgentSafetyPolicy()))
        options = PydanticAiAdapterOptions(policy=_LIST_ONLY, tool_cls=tool_cls)
        (tool,) = to_pydantic_ai_tools(toolkit, options=options)
        assert isinstance(tool, pydantic_ai.Tool)
        assert (tool.name, tool.takes_ctx) == ("honua_list_services", False)

        async def _run() -> Any:
            return await pydantic_ai.Agent(test_model(), tools=[tool]).run("Which services are there?")

        returned = [
            part.content
            for message in asyncio.run(_run()).all_messages()
            for part in message.parts
            if part.part_kind == "tool-return"
        ]
    assert [content["ok"] for content in returned] == [True]
    assert returned[0]["data"]["api_key"] == "[REDACTED]"


def test_pydantic_ai_arguments_reach_the_call() -> None:
    pydantic_ai = pytest.importorskip("pydantic_ai")
    test_model = pytest.importorskip("pydantic_ai.models.test").TestModel
    calls: list[dict[str, Any]] = []

    def executor(_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append(arguments)
        return {}

    policy = AgentSafetyPolicy(allowed_tools=frozenset({"honua_query_features"}))
    options = PydanticAiAdapterOptions(policy=policy, executor=executor)
    tools = to_pydantic_ai_tools(default_tool_registry(), options=options)

    async def _run() -> None:
        await pydantic_ai.Agent(test_model(), tools=tools).run("Query the parcels.")

    asyncio.run(_run())
    assert len(calls) == 1
    assert {"service_id", "layer_id"} <= set(calls[0])
