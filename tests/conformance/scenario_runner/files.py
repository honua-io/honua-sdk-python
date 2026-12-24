"""Scenarios R15 and R17: file sources and agent tools."""

from __future__ import annotations

import urllib.request
from typing import Any

from honua_sdk import HonuaClient
from honua_sdk.agent_tools import AgentSafetyPolicy, HonuaAgentToolkit, ToolkitOptions
from honua_sdk.io import FlatGeobufReadOptions, GeoParquetReadOptions, read_flatgeobuf, read_geoparquet
from honua_sdk.models import QueryFeature, Result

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


def _in_file(combined: dict[str, Any]) -> dict[str, Any]:
    return {
        "where": combined["where"],
        "bbox": tuple(combined["bbox"]),
        "time_field": "observed_at",
        "time_range": (combined["timeFrom"], combined["timeTo"]),
        "order_by": "amount ASC, objectid DESC",
    }


def _file_row_ids(result: Result[QueryFeature]) -> list[int]:
    return [int(row.properties["objectid"]) for row in result.features]


def _rows_from_geoparquet(client: HonuaClient, run: ScenarioRun, combined: dict[str, Any]) -> list[int]:
    layer_id = run.environment.layer_id("points_900")
    file = client.query_parquet(run.environment.service, layer_id, as_table=False)
    with run.loading_the_reader():
        read_geoparquet(file)
    return _file_row_ids(read_geoparquet(file, options=GeoParquetReadOptions(**_in_file(combined))))


def _rows_from_flatgeobuf(_: HonuaClient, run: ScenarioRun, combined: dict[str, Any]) -> list[int]:
    layer_id = run.environment.layer_id("points_900")
    path = run.work_directory / "points.fgb"
    layer = f"{run.environment.values['proxyUrl']}/rest/services/{run.environment.service}/FeatureServer/{layer_id}"
    address = f"{layer}/query?where=1%3D1&outFields=*&f=fgb"
    with urllib.request.urlopen(address, timeout=60) as response:
        path.write_bytes(response.read())
    with run.loading_the_reader():
        read_flatgeobuf(path)
    return _file_row_ids(read_flatgeobuf(path, options=FlatGeobufReadOptions(**_in_file(combined))))


ROWS_FROM_SOURCE = {
    "live": ("queries.combined", _rows_from_live_layer),
    "geoparquet-export": ("queries.combinedInFile", _rows_from_geoparquet),
    "flatgeobuf-file": ("queries.combinedInFile", _rows_from_flatgeobuf),
}


def file_sources_honour_query(run: ScenarioRun) -> None:
    answer, rows_from = ROWS_FROM_SOURCE[run.parameters["source"]]
    with open_client(run) as client:
        ids = rows_from(client, run, run.answer(answer))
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
