"""A registry that a host executes tells the agent when the policy lowered the limit of a call."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

import pytest

from honua_sdk.agent_tools import AgentSafetyPolicy, ToolResult, default_tool_registry
from honua_sdk.agent_tools._mcp_models import McpCallToolResult
from honua_sdk.agent_tools.adapters import McpAdapterOptions, create_mcp_tool_handlers
from honua_sdk.agent_tools.adapters._common import resolve_tool_source

_POLICY = AgentSafetyPolicy(max_features=100)
_QUERY = "honua_query_features"
_LAYER = {"service_id": "parcels", "layer_id": 0}
_ROWS = {"features": []}

Call = Callable[[Any, dict[str, Any]], ToolResult]


def _call_sync(answer: Any, arguments: dict[str, Any], tool: str = _QUERY) -> ToolResult:
    return resolve_tool_source(
        default_tool_registry(), policy=_POLICY, executor=lambda _name, _arguments: answer
    ).invoke_sync(tool, arguments)


def _call_async(answer: Any, arguments: dict[str, Any], tool: str = _QUERY) -> ToolResult:
    async def execute(_name: str, _arguments: Any) -> Any:
        return answer

    async def call() -> ToolResult:
        source = resolve_tool_source(default_tool_registry(), policy=_POLICY, executor=execute)
        return await source.invoke_async(tool, arguments)

    return asyncio.run(call())


each_entrypoint = pytest.mark.parametrize("call", [_call_sync, _call_async])
ANSWERS = {
    "data": _ROWS,
    "result": ToolResult(tool=_QUERY, ok=True, data=_ROWS, metadata={"source": "cache", "truncated": False}),
    "mcp": McpCallToolResult(content=(), structured_content=_ROWS),
}


@each_entrypoint
@pytest.mark.parametrize("answer", ANSWERS.values(), ids=ANSWERS)
def test_a_lowered_limit_is_reported(call: Call, answer: Any) -> None:
    result = call(answer, {**_LAYER, "limit": 500})
    assert (result.ok, result.data) == (True, _ROWS)
    assert (result.metadata["truncated"], result.metadata["applied_limit"]) == (True, 100)


@each_entrypoint
@pytest.mark.parametrize("limit", [{}, {"limit": None}, {"limit": 100}, {"limit": 20}])
def test_a_limit_that_was_kept_is_not_reported(call: Call, limit: dict[str, Any]) -> None:
    metadata = call(_ROWS, {**_LAYER, **limit}).metadata
    assert "truncated" not in metadata and "applied_limit" not in metadata


@each_entrypoint
def test_a_lower_limit_that_the_host_applied_is_kept(call: Call) -> None:
    answer = ToolResult(tool=_QUERY, ok=True, data=_ROWS, metadata={"truncated": True, "applied_limit": 10})
    assert call(answer, {**_LAYER, "limit": 500}).metadata["applied_limit"] == 10


def _raise_the_limit(arguments: dict[str, Any]) -> None:
    arguments["limit"] = 5000


@pytest.mark.parametrize(
    ("change", "sent", "reported"),
    [
        (lambda arguments: arguments.setdefault("limit", 50), {}, None),
        (lambda arguments: arguments.pop("limit"), {"limit": 500}, 100),
        (_raise_the_limit, {"limit": 500}, 100),
    ],
    ids=["adds a limit", "removes the limit", "changes the limit"],
)
def test_a_host_may_change_the_arguments_that_it_gets(
    change: Callable[[Any], Any], sent: dict[str, Any], reported: int | None
) -> None:
    def execute(_name: str, arguments: Any) -> Any:
        change(arguments)
        return _ROWS

    source = resolve_tool_source(default_tool_registry(), policy=_POLICY, executor=execute)
    for result in (
        source.invoke_sync(_QUERY, {**_LAYER, **sent}), asyncio.run(source.invoke_async(_QUERY, {**_LAYER, **sent}))
    ):
        assert (result.ok, result.metadata.get("applied_limit")) == (True, reported)


def test_the_limit_of_a_search_is_reported() -> None:
    assert _call_sync({"results": []}, {"query": "roads", "num": 500}, "honua_portal_search").metadata[
        "applied_limit"
    ] == 100


def test_an_agent_reads_the_lowered_limit_from_a_mounted_tool() -> None:
    options = McpAdapterOptions(policy=_POLICY, executor=lambda _name, _arguments: _ROWS)
    query = create_mcp_tool_handlers(default_tool_registry(), options=options)[_QUERY]
    answer = asyncio.run(query.call({**_LAYER, "limit": 500}))
    assert json.loads(answer["content"][0]["text"])["metadata"]["applied_limit"] == 100
