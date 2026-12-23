"""The ``agentTools`` cases of the shared contract, run on the toolkit and on tools of another MCP server."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from honua_sdk import HonuaClient, connect
from honua_sdk.agent_tools import (
    AdminToolFilter,
    AgentSafetyPolicy,
    HonuaAgentToolkit,
    ToolkitOptions,
    ToolRegistry,
    ToolResult,
    ToolSpec,
    default_tool_registry,
)
from honua_sdk.agent_tools.adapters._common import ResolvedToolSource, resolve_tool_source
from honua_sdk.agent_tools.mcp_client import McpCallToolResult, McpToolInfo
from honua_sdk.models import QueryFeature, Result

CONTRACT_PATH = Path(__file__).parent / "fixtures/sdk-contract/behavior.v1.json"
CONTRACT = json.loads(CONTRACT_PATH.read_bytes())["agentTools"]
ROW = CONTRACT["data"]["row"]
VALID_ARGUMENTS = CONTRACT["arguments"]["valid"]

_URL = "https://gis.example.com"
_READ_ONLY = {"readOnlyHint": True}
#: The capabilities by which a server says that it can run a group of tools.
_SERVER_CAPABILITIES = {
    "features": "query.features",
    "scenes": "scene.catalog",
    "sharing": "identity.portal-sharing",
    "processes": "process.ogc-api-processes",
    "jobs": "jobs.runner",
}


class _Server:
    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.requests: list[httpx.Request] = []

    def respond(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(200, json=self.answer)

    def query(self, arguments: dict[str, Any], options: ToolkitOptions | None = None) -> ToolResult:
        with HonuaClient(_URL, transport=httpx.MockTransport(self.respond)) as client:
            return HonuaAgentToolkit(client, options).invoke(CONTRACT["arguments"]["tool"], arguments)


class _BridgedServer:
    """Another MCP server whose one tool is offered through the governed registry."""

    def __init__(self, result: McpCallToolResult) -> None:
        self.result = result
        self.calls: list[Any] = []

    def _call(self, _name: str, arguments: Any) -> McpCallToolResult:
        self.calls.append(arguments)
        return self.result

    def offer(self, annotations: dict[str, bool] | None) -> tuple[ToolSpec, ResolvedToolSource]:
        spec = ToolSpec.from_mcp(McpToolInfo(name="parks", annotations=annotations))
        return spec, resolve_tool_source(ToolRegistry([spec]), executor=self._call)


def _case_id(case: dict[str, Any]) -> str:
    return json.dumps(case, sort_keys=True)[:80]


def test_data_columns_and_values_are_returned_unchanged() -> None:
    local = _Server({"features": [{"attributes": ROW}]}).query(VALID_ARGUMENTS)
    _spec, bridged = _BridgedServer(McpCallToolResult(structured_content=ROW)).offer(_READ_ONLY)

    assert local.data["features"][0]["attributes"] == ROW
    assert bridged.invoke_sync("parks", {}).data == ROW


@pytest.mark.parametrize("case", CONTRACT["arguments"]["refused"], ids=_case_id)
def test_unknown_or_mistyped_arguments_are_refused_before_a_request(case: dict[str, Any]) -> None:
    server = _Server({"features": []})
    result = server.query(case["arguments"])
    assert result.ok is False and result.error is not None
    assert result.error.code == CONTRACT["arguments"]["errorCode"]
    assert f"'{case['names']}'" in result.error.message
    assert server.requests == []


@pytest.mark.parametrize("case", CONTRACT["limits"]["cases"], ids=_case_id)
def test_a_shortened_result_says_so(case: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    rows = tuple(QueryFeature(id=index, properties=ROW) for index in range(case["returned"]))
    page = Result(features=rows, exceeded_transfer_limit=case["moreExist"])
    monkeypatch.setattr(HonuaClient, "layer", lambda *_args: SimpleNamespace(query=lambda _query: page))
    options = ToolkitOptions(policy=AgentSafetyPolicy(max_features=CONTRACT["limits"]["maximum"]))

    result = _Server({}).query({"service_id": "parks", "layer_id": 0, "limit": case["requested"]}, options)

    assert result.ok is True
    assert result.metadata.get("truncated", False) is case["truncated"]
    assert result.metadata.get("applied_limit") == case["appliedLimit"]
    assert result.data["exceededTransferLimit"] is case["moreExist"]


@pytest.mark.parametrize("case", CONTRACT["hints"], ids=_case_id)
def test_tool_hints_reach_the_host_and_decide_whether_approval_is_needed(case: dict[str, Any]) -> None:
    server = _BridgedServer(McpCallToolResult())
    spec, source = server.offer(case["annotations"])

    published = spec.to_mcp()["annotations"]
    assert published == {"readOnlyHint": case["readOnly"], "destructiveHint": case["destructive"]}
    assert (spec not in source.specs) is case["needsApproval"]

    result = source.invoke_sync("parks", {})
    assert result.ok is not case["needsApproval"]
    assert len(server.calls) == (0 if case["needsApproval"] else 1)
    if case["needsApproval"]:
        assert result.error is not None and result.error.code == "agent.safety.mutation_disabled"


def test_an_adapter_only_narrows_the_scope_and_keeps_the_registry() -> None:
    scope = CONTRACT["scope"]
    defaults = default_tool_registry()
    registry = ToolRegistry([defaults.get(name) for name in scope["registered"]])
    before = registry.list_tools()
    server = _Server({"features": []})
    with HonuaClient(_URL, transport=httpx.MockTransport(server.respond)) as client:
        policy = AgentSafetyPolicy(allowed_tools=frozenset(scope["allowed"]))
        toolkit = HonuaAgentToolkit(client, ToolkitOptions(policy=policy, registry=registry))
        converted = resolve_tool_source(toolkit, policy=AgentSafetyPolicy())
        refused = converted.invoke_sync(scope["refused"], VALID_ARGUMENTS)
        denied = AgentSafetyPolicy(denied_tools=frozenset(scope["allowed"]))
        narrowed = resolve_tool_source(toolkit, policy=denied).invoke_sync(scope["allowed"][0], VALID_ARGUMENTS)

    assert [spec.name for spec in converted.specs] == scope["allowed"]
    assert refused.error is not None and refused.error.code == scope["errorCode"]
    assert narrowed.error is not None and narrowed.error.code == "agent.safety.tool_denied"
    assert registry.list_tools() == before
    assert server.requests == []


def test_a_failed_call_is_an_outer_failure_with_the_server_explanation() -> None:
    failure = CONTRACT["failure"]
    explanation = failure["serverText"]
    envelope = {"error": {"code": 400, "message": "Unable to complete operation.", "details": [explanation]}}
    answer = McpCallToolResult.from_dict({"isError": True, "content": [{"type": "text", "text": explanation}]})
    _spec, bridged = _BridgedServer(answer).offer(_READ_ONLY)

    for result in (_Server(envelope).query(VALID_ARGUMENTS), bridged.invoke_sync("parks", {})):
        assert result.ok is False and result.error is not None
        assert failure["keeps"] in result.error.message
        assert failure["removes"] not in result.to_json()


def test_a_failure_explained_only_by_structured_content_keeps_the_explanation() -> None:
    answer = McpCallToolResult.from_dict({"isError": True, "content": [], "structuredContent": {"reason": "Unknown park."}})
    _spec, bridged = _BridgedServer(answer).offer(_READ_ONLY)
    result = bridged.invoke_sync("parks", {})
    assert result.error is not None and "Unknown park." in result.error.message


@pytest.mark.parametrize("case", CONTRACT["availability"], ids=lambda case: str(case["client"]))
def test_only_tools_that_can_run_are_listed(case: dict[str, Any]) -> None:
    listed = _listed_tools(case["client"])
    assert set(case["lists"]) <= listed
    assert listed.isdisjoint(case["omits"])


def _connect_to_server_with(capabilities: list[dict[str, Any]]) -> HonuaClient:
    def respond(request: httpx.Request) -> httpx.Response:
        is_manifest = request.url.path == "/api/v1/capabilities/manifest"
        return httpx.Response(200, json={"capabilities": capabilities}) if is_manifest else httpx.Response(404)

    return connect(_URL, transport=httpx.MockTransport(respond))


def _listed_tools(group: str | None) -> set[str]:
    if group is None:
        return {spec.name for spec in resolve_tool_source(default_tool_registry(), policy=_permit_all()).specs}
    capabilities = [
        {"id": capability, "supported": True, "enabled": True, "available": name == group}
        for name, capability in _SERVER_CAPABILITIES.items()
    ]
    with _connect_to_server_with(capabilities) as client:
        options = ToolkitOptions(policy=_permit_all(), admin_filter=AdminToolFilter(include_mutating=True))
        toolkit = HonuaAgentToolkit(client, options)
        listed = {spec.name for spec in toolkit.list_tools()}
        assert {tool["name"] for tool in toolkit.to_mcp_tools()} == listed
        assert not any(name.startswith("honua_admin_") for name in listed)
        return listed


def _permit_all() -> AgentSafetyPolicy:
    return AgentSafetyPolicy(allow_mutations=True, require_confirmation_for_mutations=False)


@pytest.mark.parametrize("state", ["supported", "enabled", "available"])
def test_a_capability_needs_every_reported_state(state: str) -> None:
    capability = {"key": "scene.catalog", "supported": True, "enabled": True, "available": True, state: False}
    with _connect_to_server_with([capability]) as client:
        assert client.discovered_capabilities.features == {"scene.catalog": False}


def test_a_tool_that_the_server_says_nothing_about_stays_listed() -> None:
    with HonuaClient(_URL) as client:
        listed = HonuaAgentToolkit(client, ToolkitOptions(policy=_permit_all())).list_tools()
    assert listed == default_tool_registry().list_tools()
