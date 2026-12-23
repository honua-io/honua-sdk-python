"""A tool call runs only when its arguments match the input schema that the tool publishes."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from honua_admin.raw import RawAdminClient, RawClientOptions
from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.agent_tools import (
    AdminToolFilter,
    AgentSafetyPolicy,
    HonuaAgentToolkit,
    ToolEffect,
    ToolErrorDetail,
    ToolkitOptions,
    ToolRegistry,
    ToolResult,
    ToolSpec,
    default_tool_registry,
)
from honua_sdk.agent_tools.adapters._common import resolve_tool_source

_URL = "https://gis.example.com"
_QUERY = "honua_query_features"
_LAYER = {"service_id": "parcels", "layer_id": 0}

Invoke = Callable[[str, dict[str, Any]], ToolResult]


@pytest.fixture
def requests() -> list[httpx.Request]:
    return []


@pytest.fixture(params=["sync", "async", "registry"])
def invoke(request: pytest.FixtureRequest, requests: list[httpx.Request]) -> Invoke:
    """Call a tool through one way that arguments enter the package. *requests* lists what was sent."""

    def answer(sent: httpx.Request) -> httpx.Response:
        requests.append(sent)
        return httpx.Response(200, json={"features": []})

    transport = httpx.MockTransport(answer)
    policy = AgentSafetyPolicy(allow_mutations=True, require_confirmation_for_mutations=False)
    options = ToolkitOptions(policy=policy)

    def run_sync(tool: str, arguments: dict[str, Any]) -> ToolResult:
        with HonuaClient(_URL, transport=transport) as client:
            return HonuaAgentToolkit(client, options).invoke(tool, arguments)

    async def run_async(tool: str, arguments: dict[str, Any]) -> ToolResult:
        async with AsyncHonuaClient(_URL, transport=transport) as client:
            return await HonuaAgentToolkit(client, options).ainvoke(tool, arguments)

    def run_registry(tool: str, arguments: dict[str, Any]) -> ToolResult:
        def execute(_name: str, _arguments: Any) -> dict[str, Any]:
            requests.append(httpx.Request("POST", _URL))
            return {}

        return resolve_tool_source(default_tool_registry(), policy=policy, executor=execute).invoke_sync(tool, arguments)

    runs: dict[str, Invoke] = {
        "sync": run_sync,
        "async": lambda tool, arguments: asyncio.run(run_async(tool, arguments)),
        "registry": run_registry,
    }
    return runs[request.param]


def _refusal(result: ToolResult) -> ToolErrorDetail:
    assert result.ok is False and result.error is not None
    assert result.error.code == "invalid_arguments"
    return result.error


@pytest.mark.parametrize(
    "case",
    [
        (_QUERY, {**_LAYER, "filter": "a = 1"}, "Unknown argument 'filter'. Did you mean 'where'?"),
        (_QUERY, {**_LAYER, "wher": "a = 1"}, "Unknown argument 'wher'. Did you mean 'where'?"),
        (_QUERY, {**_LAYER, "Fields": ["a"]}, "Unknown argument 'Fields'. Did you mean 'out_fields'?"),
        (_QUERY, {**_LAYER, "zzz": 1}, "Unknown argument 'zzz'. Valid arguments of 'honua_query_features': service_id (required)"),
        (_QUERY, {**_LAYER, "return_geometry": "false"}, "'return_geometry' must be of type boolean. Did you mean false?"),
        (_QUERY, {**_LAYER, "return_geometry": "False"}, "'return_geometry' must be of type boolean. Did you mean false?"),
        (_QUERY, {**_LAYER, "return_geometry": 0}, "'return_geometry' must be of type boolean. Valid"),
        (_QUERY, {**_LAYER, "limit": "10"}, "'limit' must be of type integer. Did you mean 10?"),
        (_QUERY, {**_LAYER, "limit": "0"}, "'limit' must be of type integer. Valid"),
        (_QUERY, {**_LAYER, "limit": 0}, "'limit' must be at least 1."),
        (_QUERY, {**_LAYER, "limit": True}, "'limit' must be of type integer."),
        (_QUERY, {**_LAYER, "limit": 2.0}, "'limit' must be of type integer."),
        (_QUERY, {**_LAYER, "offset": -1}, "'offset' must be at least 0."),
        (_QUERY, {**_LAYER, "where": 5}, "'where' must be of type string. Did you mean \"5\"?"),
        (_QUERY, {**_LAYER, "out_fields": "name"}, "'out_fields' must be of type array. Did you mean [\"name\"]?"),
        (_QUERY, {**_LAYER, "out_fields": '["a", "b"]'}, "'out_fields' must be of type array. Did you mean [\"a\", \"b\"]?"),
        (_QUERY, {**_LAYER, "out_fields": ["a", 2]}, "'out_fields[1]' must be of type string."),
        (_QUERY, {"layer_id": 0}, "'service_id' is required."),
        (_QUERY, {"service_id": None, "layer_id": 0}, "'service_id' is required."),
        ("honua_gp_list_processes", {"folder": "x"}, "Unknown argument 'folder'. Tool 'honua_gp_list_processes' takes no arguments."),
        ("honua_resolve_scene", {"scene_id": "a", "include_terrain": "no"}, "'include_terrain' must be of type boolean. Valid"),
        ("honua_gp_execute", {"process_id": "p", "inputs": "x"}, "'inputs' must be of type object."),
        ("honua_gp_execute", {"process_id": "p", "inputs": {}, "timeout_seconds": 0}, "'timeout_seconds' must be at least 0.1."),
        ("honua_gp_execute", {"process_id": "p", "inputs": {}, "timeout_seconds": float("inf")}, "must be of type number."),
    ],
)
def test_a_wrong_argument_is_refused_by_name_before_a_request(
    invoke: Invoke, requests: list[httpx.Request], case: tuple[str, dict[str, Any], str]
) -> None:
    tool, arguments, explanation = case
    assert explanation in _refusal(invoke(tool, arguments)).message
    assert requests == []


def test_every_problem_is_reported_at_once(invoke: Invoke) -> None:
    message = _refusal(invoke(_QUERY, {"layer_id": "x", "limit": 0, "filter": "a"})).message
    assert all(name in message for name in ("'service_id'", "'layer_id'", "'limit'", "'filter'"))


def test_an_optional_argument_sent_as_null_counts_as_left_out(invoke: Invoke, requests: list[httpx.Request]) -> None:
    nulls = {"where": None, "out_fields": None, "return_geometry": None, "limit": None, "offset": None, "out_sr": None}
    assert invoke(_QUERY, {**_LAYER, **nulls}).ok is True
    assert len(requests) == 1


def _run(schema: dict[str, Any], arguments: dict[str, Any], effect: ToolEffect = ToolEffect.READ) -> ToolResult:
    spec = ToolSpec(name="lookup", title="Look up", description="Look up.", effect=effect, input_schema=schema)
    policy = AgentSafetyPolicy(allow_mutations=True, confirmation_token="yes")
    source = resolve_tool_source(ToolRegistry([spec]), policy=policy, executor=lambda _name, _arguments: {})
    return source.invoke_sync("lookup", arguments)


_NESTED = {
    "type": "object",
    "properties": {
        "area": {
            "type": "object",
            "properties": {"zoneId": {"type": "integer", "maximum": 9}},
            "required": ["zoneId"],
            "additionalProperties": False,
        },
        "headers": {"type": "object", "additionalProperties": {"type": "string"}},
        "mode": {"enum": ["exact", "nearest"]},
        "level": {"type": ["integer", "null"]},
        "anything": True,
    },
    "required": ["level"],
}


@pytest.mark.parametrize(
    ("arguments", "explanation"),
    [
        ({"area": {}}, "'area.zoneId' is required."),
        ({"area": {"zoneId": 10}}, "'area.zoneId' must be at most 9."),
        ({"area": {"zoneId": 1, "zoneid": 2}}, "Unknown argument 'area.zoneid'."),
        ({"area": {"zoneId": 1, "zone": 2}}, "Unknown argument 'area.zone'. Did you mean 'area.zoneId'?"),
        ({"headers": {"X-Trace": 5}}, "'headers.X-Trace' must be of type string. Did you mean \"5\"?"),
        ({"mode": "neerest"}, "'mode' must be one of [\"exact\", \"nearest\"]. Did you mean \"nearest\"?"),
        ({"headers": {"X-Trace": None}}, "'headers.X-Trace' must be of type string."),
        ({"LEVEL_": 1}, "Unknown argument 'LEVEL_'. Did you mean 'level'?"),
        ({"areas": None}, "Unknown argument 'areas'. Did you mean 'area'?"),
        ({"level": "high"}, "'level' must be of type integer or null."),
        ({"levels": 1}, "Unknown argument 'levels'. Did you mean 'level'?"),
    ],
)
def test_choices_and_nested_values_are_checked(arguments: dict[str, Any], explanation: str) -> None:
    assert explanation in _refusal(_run(_NESTED, {"level": None, **arguments})).message


def test_values_that_match_a_nested_schema_are_accepted() -> None:
    arguments = {"level": None, "area": {"zoneId": 9}, "headers": {"X-Trace": "a"}, "mode": "exact", "anything": object}
    assert _run(_NESTED, arguments).ok is True


def test_only_nulls_that_mean_left_out_are_removed() -> None:
    received: list[Any] = []
    optional: dict[str, Any] = {"zoneId": {"type": ["integer", "null"]}, "note": {"type": "string"}}
    schema = {"properties": {"area": {"type": "object", "properties": optional}, "inputs": {"type": "object"}}}
    spec = ToolSpec(name="lookup", title="Look up", description="Look up.", effect=ToolEffect.READ, input_schema=schema)
    source = resolve_tool_source(ToolRegistry([spec]), executor=lambda _name, arguments: received.append(arguments))
    source.invoke_sync("lookup", {"area": {"zoneId": None, "note": None}, "inputs": {"nodata": None}})
    assert received == [{"area": {"zoneId": None}, "inputs": {"nodata": None}}]


def test_a_mistyped_credential_is_not_repeated() -> None:
    result = _run({"properties": {"api_key": {"type": "array"}}}, {"api_key": "abcdefgh12345678"})
    assert "'api_key' must be of type array." in _refusal(result).message
    assert "abcdefgh12345678" not in result.to_json()


@pytest.mark.parametrize("arguments", ["parcels", 5, ["a"]])
def test_arguments_that_are_no_mapping_are_refused(invoke: Invoke, arguments: Any) -> None:
    assert "must be a mapping" in _refusal(invoke(_QUERY, arguments)).message


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "object"},
        {"additionalProperties": {"type": "string"}, "patternProperties": {"^x-": {"type": "integer"}}},
        {"properties": {"a": {}}, "additionalProperties": True},
        {"properties": {"a": {}}, "additionalProperties": False, "patternProperties": {"^x-": {}}},
        {"properties": {"a": {}}, "anyOf": [{"required": ["b"]}]},
    ],
)
def test_undeclared_arguments_are_accepted_when_the_schema_allows_them(schema: dict[str, Any]) -> None:
    assert _run(schema, {"x-b": 1}).ok is True


def test_nobody_is_asked_to_confirm_a_call_with_wrong_arguments() -> None:
    asked: list[Any] = []
    policy = AgentSafetyPolicy(allow_mutations=True, confirmation_callback=lambda request: not asked.append(request))
    source = resolve_tool_source(default_tool_registry(), policy=policy, executor=lambda _name, _arguments: {})
    assert "'process'" in _refusal(source.invoke_sync("honua_gp_execute", {"process": "p", "inputs": {}})).message
    assert asked == []


def test_a_tool_outside_the_policy_is_refused_as_such_whatever_its_arguments_are() -> None:
    source = resolve_tool_source(default_tool_registry(), policy=AgentSafetyPolicy(), executor=lambda _name, _arguments: {})
    result = source.invoke_sync("honua_gp_execute", {"filter": 1})
    assert result.error is not None and result.error.code == "agent.safety.mutation_disabled"


def test_a_confirmation_token_is_no_unknown_argument_of_a_mutating_tool() -> None:
    schema = {"type": "object", "properties": {"id": {"type": "string"}}, "additionalProperties": False}
    assert _run(schema, {"id": "a", "confirmation_token": "yes"}, ToolEffect.MUTATION).ok is True


def test_an_admin_operation_that_reads_text_takes_a_text_body(requests: list[httpx.Request]) -> None:
    def answer(sent: httpx.Request) -> httpx.Response:
        requests.append(sent)
        return httpx.Response(200, json={})

    policy = AgentSafetyPolicy(allow_mutations=True, require_confirmation_for_mutations=False)
    scope = AdminToolFilter(operation_ids=frozenset({"importLayerSldStyle"}), include_mutating=True)
    transport = httpx.MockTransport(answer)
    with (
        HonuaClient(_URL, transport=transport) as client,
        RawAdminClient(_URL, options=RawClientOptions(transport=transport)) as admin_client,
    ):
        options = ToolkitOptions(policy=policy, admin_client=admin_client, admin_filter=scope)
        toolkit = HonuaAgentToolkit(client, options)
        (tool,) = [spec.name for spec in toolkit.list_tools() if "admin" in spec.tags]
        arguments = {"path_params": {"storageLayerId": "7"}, "body": "<StyledLayerDescriptor/>"}
        assert toolkit.invoke(tool, arguments).ok is True
        assert "'body' must be of type string" in _refusal(toolkit.invoke(tool, {**arguments, "body": {}})).message
    assert [request.content for request in requests] == [b"<StyledLayerDescriptor/>"]
