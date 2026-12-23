---
type: guide
title: "Build safe AI agent tools with honua_sdk.agent_tools"
description: "Export OpenAI, Anthropic, and MCP JSON-Schema tool definitions over Honua data-plane and admin APIs with read-only safety defaults, SSRF origin checks, and structured error receipts."
resource: "https://pypi.org/project/honua-sdk/"
tags: [agent-tools, safety, mcp, schemas]
---
# Agent Tools and Safety Policy

`honua_sdk.agent_tools` provides JSON-Schema tool definitions, strict read-only
safety guardrails, and a deterministic execution wrapper (`HonuaAgentToolkit`)
for LLM and MCP hosts driving `honua-sdk` and `honua-admin`.

It mirrors the safety invariants of `@honua/sdk-js/agent-tools` and
`@honua/sdk-js/agent-safety` while keeping `honua_sdk`'s top-level namespace
compact: import everything from `honua_sdk.agent_tools`.

## Quickstart (read-only default)

By default, `AgentSafetyPolicy()` disables all mutations (`allow_mutations=False`),
caps feature results to `1000`, enforces a `1 MiB` response byte budget, blocks
private/loopback/link-local SSRF targets, and masks credentials before returning
results to an LLM. A masked value reads `[REDACTED]`, and
`result.metadata["redacted_fields"]` lists the fields that were masked. Feature
attributes and geometry are your data and are returned unchanged.

```python
from honua_sdk import HonuaClient
from honua_sdk.agent_tools import HonuaAgentToolkit

with HonuaClient("https://demo.honua.io") as client:
    toolkit = HonuaAgentToolkit(client)

    openai_tools = toolkit.to_openai_tools()
    anthropic_tools = toolkit.to_anthropic_tools()
    mcp_tools = toolkit.to_mcp_tools()

    result = toolkit.invoke(
        "honua_query_features",
        {
            "service_id": "maui-parcels",
            "layer_id": 1,
            "where": "tmk_txt = '237004006'",
            "out_fields": ["tmk_txt", "taxacres"],
            "limit": 10,
        },
    )
    print(result.to_json())
```

For asynchronous hosts, construct `HonuaAgentToolkit` with `AsyncHonuaClient`
and call `await toolkit.ainvoke(tool_name, arguments)`.

## Built-in tools

| Tool name | Effect | Mutating | Description |
| --- | --- | --- | --- |
| `honua_query_features` | `read` | No | Query features from a GeoServices FeatureServer layer with bounded limits. |
| `honua_describe_layer` | `read` | No | Inspect layer metadata, fields, geometry type, spatial reference, and extent. |
| `honua_list_services` | `read` | No | List published services in the GeoServices catalog. |
| `honua_list_scenes` | `read` | No | List published 3D scenes and advertised capabilities. |
| `honua_resolve_scene` | `read` | No | Resolve render-ready 3D tileset and terrain endpoints for a scene. |
| `honua_portal_search` | `read` | No | Search the `/sharing/rest` catalog with bounded pagination. |
| `honua_gp_list_processes` | `read` | No | List server-side OGC API Processes geoprocessing tools. |
| `honua_gp_execute` | `job` | Yes | Submit and wait on a server-side geoprocessing job (requires `allow_mutations=True`). |
| `honua_gp_get_job` | `read` | No | Wait again for a job that was already submitted, and return its outputs. |

A job that runs longer than `timeout_seconds` is not cancelled. The result has `ok: true`
with the `job_id`, the last known `status`, and a `next_step` that says to check the same
job with `honua_gp_get_job`, so an agent has no reason to submit it a second time. A policy
that lists `honua_gp_execute` in `allowed_tools` should list `honua_gp_get_job` too.

## Argument checks

Every call is checked against the tool's published input schema before anything is
sent. A misspelled or unknown argument, a missing required one, and a value of the
wrong type, choice, or range are refused with the code `invalid_arguments`. The
message names each wrong argument, suggests the closest valid one, and lists the
arguments that the tool takes:

```text
Unknown argument 'filter'. Did you mean 'where'? Valid arguments of 'honua_query_features': service_id (required), layer_id (required), where, ...
Argument 'return_geometry' must be of type boolean. Did you mean false? Valid arguments of ...
```

An optional argument sent as `null` counts as left out. The same check runs for
tools mounted in LangChain, PydanticAI, or an MCP server.

## Safety policy and confirmation gates

Configure `AgentSafetyPolicy` inside `ToolkitOptions` to constrain tools,
origins, row/byte limits, and explicit confirmation for mutating operations:

```python
from honua_sdk import HonuaClient
from honua_sdk.agent_tools import (
    AgentSafetyPolicy,
    ConfirmationRequest,
    HonuaAgentToolkit,
    ToolkitOptions,
)


def approve(request: ConfirmationRequest) -> bool:
    return request.tool_name == "honua_gp_execute"


policy = AgentSafetyPolicy(
    allow_mutations=True,
    allowed_origins=frozenset({"https://demo.honua.io"}),
    max_features=250,
    max_response_bytes=262_144,
    confirmation_callback=approve,
)

with HonuaClient("https://demo.honua.io") as client:
    toolkit = HonuaAgentToolkit(client, ToolkitOptions(policy=policy))
    result = toolkit.invoke(
        "honua_gp_execute",
        {"process_id": "geometry.buffer", "inputs": {"distance": 100}},
    )
```

Alternatively, set `confirmation_token="..."` on `AgentSafetyPolicy` and pass a
matching `confirmation_token` argument from your host approval flow. The token
is verified in constant time and stripped before arguments are forwarded.

## Admin raw operation schemas

`build_admin_raw_tool_schemas()` generates JSON-Schema `ToolSpec` definitions
directly from `honua_admin.raw.ADMIN_OPERATIONS`. Mutating operations are
excluded unless `AdminToolFilter(include_mutating=True)` is explicitly set:

```python
from honua_admin.raw import RawAdminClient, RawClientOptions
from honua_sdk import HonuaClient
from honua_sdk.agent_tools import AdminToolFilter, HonuaAgentToolkit, ToolkitOptions

with (
    HonuaClient("https://demo.honua.io") as data_client,
    RawAdminClient(
        "https://demo.honua.io",
        options=RawClientOptions(api_key="<admin-key>"),
    ) as admin_client,
):
    toolkit = HonuaAgentToolkit(
        data_client,
        ToolkitOptions(
            admin_client=admin_client,
            admin_filter=AdminToolFilter(tags=frozenset({"Services"}), include_mutating=False),
        ),
    )
    tools = toolkit.list_tools()
```

## Deterministic error envelopes

`invoke()` and `ainvoke()` never return raw Python tracebacks. Safety refusals
(`AgentSafetyViolation`), transport timeouts, validation errors, and
`TerminalFailureReceipt`-backed HTTP/gRPC/geoprocessing failures serialize into
a uniform `ToolResult` envelope with `ok: false`, `code`, `kind`, `retryable`,
and actionable `guidance`.

## Framework adapters (LangChain, PydanticAI, MCP)

To mount governed `HonuaAgentToolkit` tools directly into LangChain, PydanticAI,
or MCP servers (`FastMCP`, `MCPServer`, or the low-level `Server`) with zero hard dependencies,
see [AI Framework Adapters and Local Geospatial I/O](ai-adapters-and-local-io.md)
and [`examples/ai_adapters_and_local_io.py`](https://github.com/honua-io/honua-sdk-python/blob/trunk/examples/ai_adapters_and_local_io.py).

## Agent skills gate

`python scripts/verify_skills.py` checks every skill admitted under `skills/`
against its evidence entry in `skills/manifest.json`.
