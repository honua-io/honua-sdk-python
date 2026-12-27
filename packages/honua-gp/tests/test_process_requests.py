"""Every tool sends a request that the server's process description allows, for every option it documents."""

from __future__ import annotations

import inspect
from collections.abc import Callable, Mapping
from typing import Any

import pytest
from _promoted_fakes import SAMPLE_LAYERS, setup_session
from _tool_calls import LAYER, OPTION_VALUES, REQUIRED_ARGUMENTS
from eval._stub import _StubProcessesClient
from eval.process_rules import check_request, rule_of, rules
from scripts.process_contract import CANONICAL_PROCESS_ID, ProcessRejectedError, contract

import honua_gp
from honua_gp import RasterReference, _process_tools, _spatial_join
from honua_gp._compat import COMPAT
from honua_gp._process_filter import process_filter

_NEEDED_WITH: dict[tuple[str, str], dict[str, Any]] = {
    ("analysis.Buffer", "dissolve_field"): {"dissolve_option": "LIST"},
    ("analysis.SpatialJoin", "search_radius"): {"match_option": "WITHIN_A_DISTANCE"},
}

every_tool = pytest.mark.parametrize("tool", REQUIRED_ARGUMENTS)


def _function(tool: str) -> Callable[..., Any]:
    namespace, name = tool.split(".")
    return getattr(getattr(honua_gp, namespace), name)


def _documented_options(tool: str) -> tuple[str, ...]:
    return COMPAT[tool].positional_params or tuple(inspect.signature(_function(tool)).parameters)


def _described_values(tool: str) -> dict[str, tuple[str, ...]]:
    """The values that the server allows for each option of *tool* whose description lists them."""

    described = rules().get(COMPAT[tool].process_id or "", {})
    return {
        option: tuple(described[name]["allowedValues"])
        for option, name in COMPAT[tool].param_map.items()
        if COMPAT[tool].backend == "raster" and "allowedValues" in described.get(name, {})
    }


def _accepted_values(tool: str) -> dict[str, tuple[Any, ...]]:
    return {**OPTION_VALUES.get(tool, {}), **_described_values(tool)}


def _option_calls() -> list[tuple[str, str, Any]]:
    return [
        (tool, option, value)
        for tool in REQUIRED_ARGUMENTS
        for option, values in _accepted_values(tool).items()
        for value in values
    ]


class _FinishedProcesses(_StubProcessesClient):
    """Accepts a request with a job that is already done, so that no test waits."""

    def execute(self, process_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return {**super().execute(process_id, payload), "status": "successful"}


@pytest.fixture
def processes(stub_clients: Any) -> _StubProcessesClient:
    """A server that answers each request as its process descriptions require."""

    processes = _FinishedProcesses()
    honua_gp.configure(processes_client=processes)
    honua_gp.env.overwriteOutput = True
    return processes


def _sent(processes: _StubProcessesClient, tool: str, **options: Any) -> tuple[str, Mapping[str, Any]]:
    """Run *tool* and return the process and the inputs of its one request."""

    _function(tool)(**{**REQUIRED_ARGUMENTS[tool], **options})
    ((process_id, payload),) = processes.calls
    if process_id != CANONICAL_PROCESS_ID:
        return process_id, payload["inputs"]
    (step,) = payload["inputs"]["plan"]["steps"]
    return step["processId"], step["inputs"]


def test_every_option_of_every_process_tool_is_covered() -> None:
    assert set(REQUIRED_ARGUMENTS) == {name for name, entry in COMPAT.items() if entry.backend in {"process", "raster"}}
    for tool, required in REQUIRED_ARGUMENTS.items():
        assert set(_documented_options(tool)) - {"parameters"} == {*required, *_accepted_values(tool)}, tool


@every_tool
def test_the_required_arguments_make_an_allowed_request(processes: _StubProcessesClient, tool: str) -> None:
    assert _sent(processes, tool)[0] == COMPAT[tool].process_id


@pytest.mark.parametrize("call", _option_calls(), ids=lambda call: "-".join(map(str, call)))
def test_an_option_makes_an_allowed_request(processes: _StubProcessesClient, call: tuple[str, str, Any]) -> None:
    tool, option, value = call

    _, inputs = _sent(processes, tool, **{**_NEEDED_WITH.get((tool, option), {}), option: value})

    assert COMPAT[tool].param_map.get(option) in {None, *inputs}


@pytest.mark.parametrize("tool", [name for name in REQUIRED_ARGUMENTS if COMPAT[name].backend == "raster"])
def test_a_raster_tool_passes_on_each_remaining_input(processes: _StubProcessesClient, tool: str) -> None:
    process_id = COMPAT[tool].process_id or ""
    data = {"source", "layerId", "rasterId", "sources", "points", "zones"}
    samples = {"string": "auto", "integer": 1, "number": 1.5}
    remaining = {
        name: samples[rule["schema"]["type"]]
        for name, rule in contract()[process_id]["inputs"].items()
        if name not in {*data, *COMPAT[tool].param_map.values()}
    }

    _, inputs = _sent(processes, tool, parameters=remaining)

    assert set(remaining) <= set(inputs)


@pytest.mark.parametrize("reference", [RasterReference.from_raster_id(7), RasterReference.from_layer_id(7)])
def test_a_registered_raster_makes_an_allowed_request(
    processes: _StubProcessesClient, reference: RasterReference
) -> None:
    _, inputs = _sent(processes, "sa.Slope", in_raster=reference)

    assert "source" not in inputs


@pytest.mark.parametrize(
    ("tool", "layer_option"),
    [
        ("analysis.Buffer", "in_features"),
        ("analysis.SpatialJoin", "target_features"),
        ("management.Dissolve", "in_features"),
    ],
)
def test_the_filters_of_a_layer_and_a_tool_make_one_allowed_filter(
    processes: _StubProcessesClient, tool: str, layer_option: str
) -> None:
    honua_gp.management.MakeFeatureLayer(LAYER, "named", "name <> 'x'")
    honua_gp.management.MakeFeatureLayer("named", "nested", "(count > 1 AND (count < 9))")

    _, inputs = _sent(processes, tool, **{layer_option: "nested", "where_clause": "zone IN (1, 2)"})

    assert inputs["where"] == "name <> 'x' AND count > 1 AND count < 9 AND zone IN (1, 2)"


@pytest.mark.parametrize(
    "clause",
    ["count IS NOT NULL", "a NOT LIKE 'x%'", "a IN ('x (y)', 'z')", "a->>'k' = 'it''s'", "नाम = 'x'", "nai\u0308ve='x'"],
)
def test_a_filter_that_a_process_can_read_is_sent_as_written(clause: str) -> None:
    assert process_filter("layer", clause) == clause
    assert process_filter("layer", f"({clause})", "1 = 1", " ", "TRUE") == clause


def test_a_filter_that_is_always_true_is_left_out() -> None:
    assert process_filter("layer", "1=1", "(true)") is None


@pytest.mark.parametrize(
    ("tool", "option"), [("management.CalculateField", "where_clause"), ("management.Append", "expression")]
)
def test_an_inline_tool_reads_only_the_rows_that_its_filter_selects(tool: str, option: str) -> None:
    client, _ = setup_session(SAMPLE_LAYERS)

    _function(tool)(**{**REQUIRED_ARGUMENTS[tool], option: "count > 5"})

    assert [query["where"] for query in client.queries].count("count > 5") == 1


@pytest.mark.parametrize(
    "clause",
    ["a = 1 OR b = 2", "(a = 1) OR (b = 2)", "NOT (a = 1)", "a BETWEEN 1 AND 2", "UPPER(a) = 'X'", "a = 1 AND", "(a = 1"],
)
def test_a_filter_that_a_process_cannot_read_is_refused(processes: _StubProcessesClient, clause: str) -> None:
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="processes cannot apply"):
        _sent(processes, "analysis.Buffer", where_clause=clause)
    assert processes.calls == []


def test_a_tool_that_sends_an_undeclared_input_fails(
    processes: _StubProcessesClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_buffer = _process_tools._PROJECTORS["analysis.Buffer"]

    def with_undeclared_input(bound: Mapping[str, Any], *, session: Any, projected: Any) -> None:
        project_buffer(bound, session=session, projected=projected)
        projected.inputs["lineSide"] = "FULL"

    monkeypatch.setitem(_process_tools._PROJECTORS, "analysis.Buffer", with_undeclared_input)

    with pytest.raises(honua_gp.ExecuteError, match="Unknown input 'lineSide'"):
        _sent(processes, "analysis.Buffer")


@pytest.mark.parametrize(
    "tool", ["analysis.Buffer", "analysis.SpatialJoin", "management.Dissolve", "management.Project"]
)
def test_a_tool_that_sends_a_layer_number_without_its_service_fails(
    processes: _StubProcessesClient, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    for module in (_process_tools, _spatial_join):
        monkeypatch.setattr(module, "process_layer_name", lambda *_args, **_options: "0")

    with pytest.raises(honua_gp.ExecuteError, match="ayerId' of process .* does not follow"):
        _sent(processes, tool)


@pytest.mark.parametrize(
    ("change", "refusal"),
    [
        ({"distance": "far"}, "'distance'"),
        ({"distance": None}, "'distance' must not be null"),
        ({"unit": "yards"}, "'unit'.*does not follow"),
        ({"unit": "meters,feet"}, "'unit'.*does not follow"),
        ({"layerId": "0"}, "'layerId'.*does not follow"),
        ({"where": "(a = 1) AND (b = 2)"}, "'where'.*does not follow"),
        ({"where": "a = 1 OR b = 2"}, "'where'.*does not follow"),
        ({"where": "a IN (x, y OR 1)"}, "'where'.*does not follow"),
        ({"groupByFields": "name;count"}, "'groupByFields'.*does not follow"),
        ({"objectIds": "[1, 2]"}, "'objectIds'.*does not follow"),
    ],
)
def test_a_request_that_breaks_the_description_is_refused(change: dict[str, Any], refusal: str) -> None:
    allowed = {"layerId": "roads/0", "distance": 5, "unit": "meters", "where": "name = 'a AND b' AND count > 1"}
    check_request("analytics.buffer-aggregate", allowed)

    with pytest.raises(ProcessRejectedError, match=refusal):
        check_request("analytics.buffer-aggregate", {**allowed, **change})


def test_a_request_without_a_required_input_is_refused() -> None:
    with pytest.raises(ProcessRejectedError, match="MISSING_REQUIRED_PARAMETER: 'distance'"):
        check_request("analytics.buffer-aggregate", {"layerId": "roads/0"})


@pytest.mark.parametrize(
    ("description", "rule"),
    [
        ("Units. Allowed values: a (default, for b), c. Defaults to a.", {"allowedValues": ["a", "c"]}),
        ("Comma-separated names. Allowed values: count, sum.", {"allowedValues": ["count", "sum"], "isList": True}),
        ("Join layer identifier. Required.", {"holds": "layer"}),
        ("Comma-separated attribute columns used to group features.", {"holds": "columns"}),
        ("Comma-separated feature identifiers to limit the analysis to.", {"holds": "ids"}),
        ("Catalog raster layer identifier. Resolved at submit time.", None),
        ("Buffer distance value in the supplied unit.", None),
    ],
)
def test_the_wording_of_a_description_gives_its_rule(description: str, rule: dict[str, Any] | None) -> None:
    assert rule_of(description) == rule


def test_every_rule_belongs_to_a_declared_input() -> None:
    for process_id, inputs in rules().items():
        assert set(inputs) <= set(contract()[process_id]["inputs"]), process_id
