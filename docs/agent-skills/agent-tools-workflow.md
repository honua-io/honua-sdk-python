---
type: guide
title: "Skill draft: governed AI agent tools workflow"
description: "Expose HonuaAgentToolkit schemas for OpenAI, Anthropic, and MCP, enforce read-only AgentSafetyPolicy defaults, and confirm mutating geoprocessing calls."
tags: [agent-skills, agent-tools, safety, mcp]
---
# Governed AI Agent Tools Workflow

Status: **draft** (locally verified against a loopback mock server, not yet
admitted under `skills/`).

## Read-only discovery and structured errors

`AgentSafetyPolicy()` defaults to `allow_mutations=False`,
`allow_private_networks=False`, and `max_features=1000`. Opt into
`allow_private_networks=True` only for local dev or test harnesses.

```python
import os

from honua_sdk import connect
from honua_sdk.agent_tools import AgentSafetyPolicy, HonuaAgentToolkit, ToolkitOptions

base_url = os.environ.get("HONUA_BASE_URL", "https://demo.honua.io")
is_local = os.environ.get("HONUA_ALLOW_PRIVATE_NETWORKS") == "1"
policy = AgentSafetyPolicy(max_features=50, allow_private_networks=is_local)

with connect(base_url) as client:
    toolkit = HonuaAgentToolkit(client, ToolkitOptions(policy=policy))
    print("schemas:", len(toolkit.to_openai_tools()), len(toolkit.to_anthropic_tools()), len(toolkit.to_mcp_tools()))

    layers = toolkit.invoke("honua_list_layers", {"service_id": "maui-parcels"})
    count = toolkit.invoke(
        "honua_layer_count",
        {"service_id": "maui-parcels", "layer_id": 1, "where": "taxacres > 1"},
    )
    stats = toolkit.invoke(
        "honua_layer_statistics",
        {
            "service_id": "maui-parcels",
            "layer_id": 1,
            "stats": [{"field": "taxacres", "statistic_type": "sum", "out_field": "total"}],
            "group_by": ["zone_code"],
        },
    )
    bad = toolkit.invoke("honua_query_features", {"service_id": "maui-parcels", "layer_id": 1, "filter": "1=1"})
    print("layers_ok:", layers.ok, "count:", count.data, "stats_ok:", stats.ok)
    print("bad_ok:", bad.ok, "bad_code:", bad.error.code if bad.error else None)
```

## Confirmed geoprocessing execution

`honua_gp_execute` stays hidden until `allow_mutations=True`. Keep
`honua_gp_get_job` allowed if you restrict `allowed_tools` so timed-out jobs can
be polled instead of resubmitted.

```python
import os

from honua_sdk import connect
from honua_sdk.agent_tools import (
    AgentSafetyPolicy,
    ConfirmationRequest,
    HonuaAgentToolkit,
    ToolkitOptions,
)

base_url = os.environ.get("HONUA_BASE_URL", "https://demo.honua.io")
is_local = os.environ.get("HONUA_ALLOW_PRIVATE_NETWORKS") == "1"


def approve(req: ConfirmationRequest) -> bool:
    return req.tool_name == "honua_gp_execute" and req.arguments.get("process_id") == "geometry.buffer"


policy = AgentSafetyPolicy(
    allow_mutations=True,
    allow_private_networks=is_local,
    confirmation_callback=approve,
)

with connect(base_url) as client:
    toolkit = HonuaAgentToolkit(client, ToolkitOptions(policy=policy))
    job = toolkit.invoke(
        "honua_gp_execute",
        {"process_id": "geometry.buffer", "inputs": {"distance": 100}, "timeout_seconds": 5},
    )
    print("gp_ok:", job.ok, "data:", job.data)
```

## Common traps

- **Unknown arguments return `ok=False`, never raise.** Check `result.ok` and
  `result.error.message` (includes closest-match suggestions).
- **Loopback URLs are blocked by default.** Only enable
  `allow_private_networks=True` in local test harnesses.
