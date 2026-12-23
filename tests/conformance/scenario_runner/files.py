"""Scenarios R15 and R17: file sources and agent tools."""

from __future__ import annotations

from typing import Any

from honua_sdk import HonuaClient
from honua_sdk.agent_tools import AgentSafetyPolicy, HonuaAgentToolkit, ToolkitOptions

from .environment import ScenarioRun, sha256_of
from .sources import open_client, open_layer, read_all, row_ids

TOOL_NAME = "honua_query_features"


def _rows_from_live_layer(client: HonuaClient, run: ScenarioRun, combined: dict[str, Any]) -> list[int]:
    from datetime import datetime

    bounds = (datetime.fromisoformat(combined[name]) for name in ("timeFrom", "timeTo"))
    time_range = ",".join(str(int(bound.timestamp() * 1000)) for bound in bounds)
    source = open_layer(client, run, run.environment.layer_id("points_50k"))
    return row_ids(
        read_all(
            source,
            where=combined["where"],
            bbox=tuple(combined["bbox"]),
            order_by="amount ASC, objectid DESC",
            extra_params={"time": time_range},
        )
    )


def file_sources_honour_query(run: ScenarioRun) -> None:
    combined = run.answer("queries.combined")
    source = run.parameters["source"]
    if source == "live":
        with open_client(run) as client:
            ids = _rows_from_live_layer(client, run, combined)
    elif source == "geoparquet-export":
        raise RuntimeError("the SDK decodes a GeoParquet export but has no call that queries the file")
    else:
        raise RuntimeError("the SDK reads a FlatGeobuf file by bbox only, with no filter, time range or order")
    run.observations.update(rowCount=len(ids), orderedIdsSha256=sha256_of(ids))


def agent_tools_keep_columns(run: ScenarioRun) -> None:
    arguments = {
        "service_id": run.environment.service,
        "layer_id": run.environment.layer_id("edge"),
        "out_fields": ["*"],
        "limit": 1,
    }
    with open_client(run) as client:
        origin = frozenset({run.environment.values["proxyUrl"]})
        policy = AgentSafetyPolicy(allowed_origins=origin, allow_private_networks=True)
        toolkit = HonuaAgentToolkit(client, ToolkitOptions(policy=policy))
        answered = toolkit.invoke(TOOL_NAME, arguments)
        if not answered.ok:
            raise RuntimeError(f"the tool call failed: {answered.error}")
        run.observations["columns"] = sorted(answered.data["features"][0]["attributes"])
        run.environment.proxy.clear_log()
        refused = toolkit.invoke(TOOL_NAME, {**arguments, "undeclared_argument": True})
    run.observations["unknownArgumentRefused"] = not refused.ok and not run.environment.proxy.requests()
