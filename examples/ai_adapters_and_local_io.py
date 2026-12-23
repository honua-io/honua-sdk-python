"""Runnable offline walkthrough of AI Framework Adapters and Local Geospatial I/O.

Demonstrates LangChain, PydanticAI, and MCP adapters over governed Honua agent
tools with ``AgentSafetyPolicy`` enforcement, plus zero-dependency geospatial CSV
round-tripping and FlatGeobuf option configuration with zero optional packages or
external servers required.
"""

from __future__ import annotations

import asyncio
import io
import json
from dataclasses import dataclass
from typing import Any

import httpx

from honua_sdk import HonuaClient
from honua_sdk.agent_tools import AgentSafetyPolicy
from honua_sdk.agent_tools.adapters import (
    LangChainAdapterOptions,
    McpAdapterOptions,
    PydanticAiAdapterOptions,
    build_pydantic_ai_tool_definitions,
    create_mcp_tool_handlers,
    register_mcp_tools,
    to_langchain_tools,
)
from honua_sdk.io import (
    CsvReadOptions,
    CsvWriteOptions,
    FlatGeobufReadOptions,
    read_csv_features,
    write_csv_features,
)

_SAMPLE_CSV = (
    "site_id,name,latitude,longitude\n"
    "S1,Honolulu Harbor,21.3099,-157.8581\n"
    "S2,Kailua Bay,21.4022,-157.7394\n"
)


class _DuckStructuredTool:
    """Minimal LangChain StructuredTool stand-in for zero-dependency execution."""

    def __init__(self, **kwargs: Any) -> None:
        self.name: str = kwargs["name"]
        self.func: Any = kwargs.get("func")
        self.coroutine: Any = kwargs.get("coroutine")
        self.metadata: dict[str, Any] = kwargs.get("metadata", {})

    @classmethod
    def from_function(cls, **kwargs: Any) -> _DuckStructuredTool:
        return cls(**kwargs)


class _DuckFastMcpServer:
    """Minimal FastMCP-compatible server stand-in exposing ``add_tool``."""

    def __init__(self) -> None:
        self.registered: dict[str, Any] = {}

    def add_tool(self, fn: Any, *, name: str, description: str, **_options: Any) -> None:
        self.registered[name] = (fn, description)


@dataclass(frozen=True)
class AiAdaptersAndLocalIoSummary:
    """Structured receipt produced by :func:`run_example`."""

    langchain_tool_names: tuple[str, ...]
    langchain_redaction_verified: bool
    pydantic_ai_tool_count: int
    mcp_registered_names: tuple[str, ...]
    mcp_capped_feature_count: int
    csv_loaded_count: int
    csv_roundtrip_wkt_rows: int
    fgb_read_options_max: int | None


def build_mock_transport() -> httpx.MockTransport:
    """Build an ``httpx.MockTransport`` serving catalog and FeatureServer query routes."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/rest/services"):
            return httpx.Response(
                200,
                json={"services": [{"name": "parcels", "type": "FeatureServer"}], "api_key": "must-be-scrubbed"},
            )
        if request.url.path.endswith("/query"):
            count = int(request.url.params.get("resultRecordCount", "10"))
            features = [{"attributes": {"OBJECTID": idx + 1}} for idx in range(count)]
            return httpx.Response(200, json={"features": features})
        return httpx.Response(404, json={"error": {"code": 404, "message": f"No mock route for {request.url.path}"}})

    return httpx.MockTransport(handler)


def _run_adapters(client: HonuaClient) -> tuple[tuple[str, ...], bool, int, tuple[str, ...], int]:
    policy = AgentSafetyPolicy(
        allowed_tools=frozenset({"honua_list_services", "honua_query_features"}),
        max_features=3,
    )
    lc_tools = to_langchain_tools(
        client,
        options=LangChainAdapterOptions(policy=policy, tool_cls=_DuckStructuredTool, output_format="json"),
    )
    list_tool = next(tool for tool in lc_tools if tool.name == "honua_list_services")
    list_payload = json.loads(list_tool.func())
    scrubbed = "must-be-scrubbed" not in json.dumps(list_payload)

    pai_defs = build_pydantic_ai_tool_definitions(client, options=PydanticAiAdapterOptions(policy=policy))
    mcp_server = _DuckFastMcpServer()
    registered = register_mcp_tools(mcp_server, client, options=McpAdapterOptions(policy=policy))
    handlers = create_mcp_tool_handlers(client, options=McpAdapterOptions(policy=policy))

    async def _invoke_mcp() -> dict[str, Any]:
        return await handlers["honua_query_features"].call({"service_id": "parcels", "layer_id": 0, "limit": 50})

    mcp_result = asyncio.run(_invoke_mcp())
    capped_count = len(mcp_result["structuredContent"]["data"]["features"])
    return tuple(tool.name for tool in lc_tools), scrubbed, len(pai_defs), registered, capped_count


def _run_local_io() -> tuple[int, int, int | None]:
    loaded = read_csv_features(io.StringIO(_SAMPLE_CSV), options=CsvReadOptions(id_column="site_id"))
    wkt_stream = io.StringIO()
    written = write_csv_features(loaded, wkt_stream, options=CsvWriteOptions(geometry_mode="wkt", wkt_column="geom_wkt"))
    reloaded = read_csv_features(io.StringIO(wkt_stream.getvalue()), options=CsvReadOptions(wkt_column="geom_wkt"))
    fgb_opts = FlatGeobufReadOptions(bbox=(-158.0, 21.2, -157.7, 21.5), columns=("name",), max_features=25)
    return len(loaded.features), min(written, len(reloaded.features)), fgb_opts.max_features


def run_example(transport: httpx.BaseTransport | None = None) -> AiAdaptersAndLocalIoSummary:
    """Execute governed AI adapter bridges and local geospatial I/O offline."""
    active_transport = transport or build_mock_transport()
    with HonuaClient("https://demo.honua.example", transport=active_transport) as client:
        lc_names, scrubbed, pai_count, mcp_names, capped_count = _run_adapters(client)
    csv_loaded, csv_wkt_rows, fgb_max = _run_local_io()

    return AiAdaptersAndLocalIoSummary(
        langchain_tool_names=lc_names,
        langchain_redaction_verified=scrubbed,
        pydantic_ai_tool_count=pai_count,
        mcp_registered_names=mcp_names,
        mcp_capped_feature_count=capped_count,
        csv_loaded_count=csv_loaded,
        csv_roundtrip_wkt_rows=csv_wkt_rows,
        fgb_read_options_max=fgb_max,
    )


def format_summary(summary: AiAdaptersAndLocalIoSummary) -> str:
    """Format an :class:`AiAdaptersAndLocalIoSummary` for terminal output."""
    return "\n".join(
        [
            f"LangChain tools: {', '.join(summary.langchain_tool_names)} (redaction verified={summary.langchain_redaction_verified})",
            f"PydanticAI tool definitions: {summary.pydantic_ai_tool_count}",
            f"MCP registered tools: {', '.join(summary.mcp_registered_names)} (capped query count={summary.mcp_capped_feature_count})",
            f"Local CSV I/O: loaded={summary.csv_loaded_count}, WKT round-trip rows={summary.csv_roundtrip_wkt_rows}, FGB max_features={summary.fgb_read_options_max}",
        ]
    )


def main() -> int:
    """Run the offline AI adapters and local geospatial I/O example."""
    print(format_summary(run_example()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
