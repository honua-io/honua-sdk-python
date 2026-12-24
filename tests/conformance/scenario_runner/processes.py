"""Scenarios R19 and R20: the geoprocessing package on a filtered layer, and without a usable layer name."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

import honua_gp as gp

from .environment import ScenarioRun, id_hash

EXECUTION_PATH = r"/execution$"
BUFFER_OPTIONS = {"buffer_distance_or_field": "10 Meters", "dissolve_option": "NONE"}
LAYER_NAMING: Mapping[str, Mapping[str, str]] = {"none": {}, "unknown": {"in_features": "no_such_layer"}}


@contextmanager
def _geoprocessing_session(run: ScenarioRun) -> Iterator[None]:
    """Configure the package for the seeded service, and drop its layers and outputs afterwards."""
    gp.configure(base_url=run.environment.values["proxyUrl"], api_key=run.environment.values["apiKey"])
    gp.env.workspace = f"honua://services/{run.environment.service}"
    try:
        yield
    finally:
        gp.reset()


def _buffered_ids(output_name: str, **layer: Any) -> list[int]:
    result = gp.analysis.Buffer(out_feature_class=output_name, **layer, **BUFFER_OPTIONS)
    with gp.da.SearchCursor(result[0], ["OID@"]) as rows:
        return [int(object_id) for (object_id,) in rows]


def filtered_layer_in_a_process(run: ScenarioRun) -> None:
    with _geoprocessing_session(run):
        gp.management.MakeFeatureLayer("points_filtered", "large_amounts", run.answer("queries.largeAmounts.where"))
        ids = _buffered_ids("large_amounts_buffer", in_features="large_amounts")
        run.observations.update(rowCount=len(ids), idsSha256=id_hash(ids))
        selected = ", ".join(str(object_id) for object_id in run.answer("queries.largeAmounts.selectedIds"))
        gp.management.SelectLayerByAttribute("large_amounts", "NEW_SELECTION", f"objectid IN ({selected})")
        run.observations["selectedIds"] = sorted(_buffered_ids("selected_buffer", in_features="large_amounts"))


def process_without_a_known_layer(run: ScenarioRun) -> None:
    run.environment.proxy.clear_log()
    refusal, ids = "none", []
    with _geoprocessing_session(run):
        run.observations["controlRowCount"] = len(_buffered_ids("control_buffer", in_features="points_900"))
        try:
            ids = _buffered_ids("refused_buffer", **LAYER_NAMING[run.parameters["naming"]])
        except gp.ExecuteError as error:
            refusal = "typed-error"
            run.notes.append(f"{type(error).__name__}: {error}")
        except TypeError as error:
            refusal = "argument-error"
            run.notes.append(f"{type(error).__name__}: {error}")
    run.observations.update(
        refusal=refusal, rowCount=len(ids), acceptedRunCount=run.environment.proxy.accepted("POST", EXECUTION_PATH)
    )
