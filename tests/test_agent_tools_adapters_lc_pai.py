"""Unit tests for LangChain and PydanticAI agent tool adapters."""

from __future__ import annotations

import asyncio
import importlib
import json
from typing import Any

import httpx
import pytest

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


class _DuckStructuredTool:
    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs
        self.name = kwargs["name"]
        self.description = kwargs["description"]
        self.args_schema = kwargs["args_schema"]
        self.func = kwargs.get("func")
        self.coroutine = kwargs.get("coroutine")
        self.metadata = kwargs.get("metadata")

    @classmethod
    def from_function(cls, **kwargs: Any) -> "_DuckStructuredTool":
        return cls(**kwargs)


class _DuckDirectTool:
    def __init__(self, **kwargs: Any) -> None:
        self.name = kwargs["name"]
        self.func = kwargs.get("func")
        self.coroutine = kwargs.get("coroutine")


class _DuckPydanticAiTool:
    def __init__(self, function: Any, **kwargs: Any) -> None:
        self.function = function
        self.name = kwargs["name"]
        self.description = kwargs["description"]
        self.json_schema = kwargs.get("json_schema")
        self.takes_ctx = kwargs.get("takes_ctx")

    @classmethod
    def from_schema(cls, **kwargs: Any) -> "_DuckPydanticAiTool":
        fn = kwargs.pop("function")
        return cls(fn, **kwargs)


class _DuckPydanticAiDirectTool:
    def __init__(self, function: Any, **kwargs: Any) -> None:
        self.function = function
        self.name = kwargs["name"]
        self.description = kwargs["description"]
        self.takes_ctx = kwargs.get("takes_ctx", False)


def test_langchain_adapter_missing_dep_raises_install_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = importlib.import_module

    def _blocked_import(name: str, package: str | None = None) -> Any:
        if name == "langchain_core.tools":
            raise ImportError("No module named 'langchain_core'")
        return real_import(name, package)

    monkeypatch.setattr(importlib, "import_module", _blocked_import)
    with pytest.raises(ImportError, match="pip install langchain-core"):
        to_langchain_tools(default_tool_registry())


def test_langchain_adapter_preserves_safety_policy_and_executes_sync_and_async() -> None:
    policy = AgentSafetyPolicy(
        allowed_tools=frozenset({"honua_list_services", "honua_query_features"}),
        max_features=3,
    )
    client = HonuaClient("https://gis.example.com", transport=_mock_transport(), follow_redirects=False)
    try:
        tools = to_langchain_tools(
            client,
            options=LangChainAdapterOptions(policy=policy, tool_cls=_DuckStructuredTool, output_format="json"),
        )
        assert [tool.name for tool in tools] == ["honua_query_features", "honua_list_services"]

        list_tool = next(t for t in tools if t.name == "honua_list_services")
        assert list_tool.metadata["honua_effect"] == "read"
        assert list_tool.metadata["honua_mutating"] is False
        assert "properties" in list_tool.metadata["input_schema"]

        payload = json.loads(list_tool.func())
        assert payload["ok"] is True
        assert payload["data"]["api_key"] == "[REDACTED]"
        assert payload["metadata"]["redacted_fields"] == ["api_key"]

        query_tool = next(t for t in tools if t.name == "honua_query_features")
        clamped = json.loads(query_tool.func(service_id="parcels", layer_id=0, limit=50, where=None))
        assert clamped["ok"] is True
        assert len(clamped["data"]["features"]) == 3

        async_result = json.loads(asyncio.run(list_tool.coroutine()))
        assert async_result["ok"] is True
    finally:
        client.close()


def test_langchain_adapter_async_client_and_direct_ctor() -> None:
    async def _run() -> None:
        async with AsyncHonuaClient("https://gis.example.com", transport=_mock_transport(), follow_redirects=False) as client:
            tools = to_langchain_tools(
                client,
                options=LangChainAdapterOptions(
                    policy=AgentSafetyPolicy(allowed_tools=frozenset({"honua_list_services"})),
                    tool_cls=_DuckDirectTool,
                    output_format="dict",
                ),
            )
            assert len(tools) == 1
            assert tools[0].func is None
            result = await tools[0].coroutine()
            assert result["ok"] is True

    asyncio.run(_run())


def test_pydantic_ai_adapter_missing_dep_raises_install_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = importlib.import_module

    def _blocked_import(name: str, package: str | None = None) -> Any:
        if name == "pydantic_ai":
            raise ImportError("No module named 'pydantic_ai'")
        return real_import(name, package)

    monkeypatch.setattr(importlib, "import_module", _blocked_import)
    with pytest.raises(ImportError, match="pip install pydantic-ai"):
        to_pydantic_ai_tools(default_tool_registry())


def test_pydantic_ai_adapter_definitions_and_duck_typed_tools() -> None:
    client = HonuaClient("https://gis.example.com", transport=_mock_transport(), follow_redirects=False)
    toolkit = HonuaAgentToolkit(client, ToolkitOptions(policy=AgentSafetyPolicy()))
    try:
        defs = build_pydantic_ai_tool_definitions(toolkit)
        def_names = {d.name for d in defs}
        assert "honua_list_services" in def_names
        assert "honua_gp_execute" not in def_names

        tools = to_pydantic_ai_tools(
            toolkit,
            options=PydanticAiAdapterOptions(
                policy=AgentSafetyPolicy(allowed_tools=frozenset({"honua_list_services"})),
                tool_cls=_DuckPydanticAiTool,
            ),
        )
        assert len(tools) == 1
        assert tools[0].name == "honua_list_services"
        assert tools[0].json_schema["type"] == "object"
        res = asyncio.run(tools[0].function())
        assert res["ok"] is True

        direct_tools = to_pydantic_ai_tools(
            toolkit,
            options=PydanticAiAdapterOptions(
                policy=AgentSafetyPolicy(allowed_tools=frozenset({"honua_list_services"})),
                tool_cls=_DuckPydanticAiDirectTool,
            ),
        )
        assert direct_tools[0].takes_ctx is False
    finally:
        client.close()


def test_langchain_and_pydantic_ai_mocked_optional_imports(monkeypatch: pytest.MonkeyPatch) -> None:
    registry = default_tool_registry()
    real_import = importlib.import_module

    fake_pydantic = type(
        "_FakePydantic",
        (),
        {
            "Field": staticmethod(lambda *a, **kw: (a, kw)),
            "create_model": staticmethod(lambda model_name, **fields: {"model": model_name, "fields": fields}),
        },
    )
    fake_lc_mod = type("_FakeLcMod", (), {"StructuredTool": _DuckStructuredTool})
    fake_pai_root = type("_FakePaiRoot", (), {})
    fake_pai_tools = type("_FakePaiTools", (), {"Tool": _DuckPydanticAiTool})

    def _mocked_imports(name: str, package: str | None = None) -> Any:
        mapping = {
            "pydantic": fake_pydantic,
            "langchain_core.tools": fake_lc_mod,
            "pydantic_ai": fake_pai_root,
            "pydantic_ai.tools": fake_pai_tools,
        }
        return mapping[name] if name in mapping else real_import(name, package)

    monkeypatch.setattr(importlib, "import_module", _mocked_imports)
    policy = AgentSafetyPolicy(allowed_tools=frozenset({"honua_query_features"}))
    lc_pyd = to_langchain_tools(registry, options=LangChainAdapterOptions(policy=policy, executor=lambda n, a: {"ok": True}))
    assert lc_pyd[0].args_schema["model"] == "HonuaQueryFeaturesArgs"
    assert "service_id" in lc_pyd[0].args_schema["fields"]

    pai_tools = to_pydantic_ai_tools(registry, options=PydanticAiAdapterOptions(policy=policy, executor=lambda n, a: {"ok": True}))
    assert pai_tools[0].name == "honua_query_features"


def test_langchain_nested_object_schema_preserved(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = importlib.import_module
    fake_pydantic = type(
        "_FakePydantic",
        (),
        {
            "Field": staticmethod(lambda *a, **kw: (a, kw)),
            "create_model": staticmethod(lambda model_name, **fields: {"model": model_name, "fields": fields}),
        },
    )
    monkeypatch.setattr(
        importlib,
        "import_module",
        lambda name, package=None: fake_pydantic if name == "pydantic" else real_import(name, package),
    )
    nested_reg = ToolRegistry(
        (
            ToolSpec(
                name="honua_admin_get_zone",
                title="Get zone",
                description="Get alert zone",
                effect=ToolEffect.READ,
                input_schema={
                    "type": "object",
                    "properties": {
                        "path_params": {
                            "type": "object",
                            "properties": {"zoneId": {"type": "integer", "minimum": 1, "description": "Zone ID"}},
                            "required": ["zoneId"],
                        },
                        "tags": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["path_params"],
                },
            ),
        )
    )
    nested_tools = to_langchain_tools(
        nested_reg,
        options=LangChainAdapterOptions(tool_cls=_DuckStructuredTool, executor=lambda n, a: {"ok": True}),
    )
    path_model = nested_tools[0].args_schema["fields"]["path_params"][0]
    assert path_model["model"] == "HonuaAdminGetZoneArgsPathParamsModel"
    assert path_model["fields"]["zoneId"][1][1]["ge"] == 1
    assert nested_tools[0].args_schema["fields"]["tags"][0] == (list[str] | None)
