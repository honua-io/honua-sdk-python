"""Every process tool refuses an argument it cannot use before it contacts the server."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

import honua_gp
from honua_gp._compat import COMPAT

_LAYER = "honua://services/test_service/0"
_OTHER = "honua://services/test_service/1"

_LAYER_CALLS: dict[str, dict[str, Any]] = {
    "analysis.Buffer": {
        "in_features": _LAYER, "out_feature_class": "out", "buffer_distance_or_field": "5 Meters",
    },
    "analysis.Clip": {"in_features": _LAYER, "clip_features": _OTHER, "out_feature_class": "out"},
    "analysis.Intersect": {"in_features": [_LAYER, _OTHER], "out_feature_class": "out"},
    "analysis.Union": {"in_features": [_LAYER, _OTHER], "out_feature_class": "out"},
    "analysis.Erase": {"in_features": _LAYER, "erase_features": _OTHER, "out_feature_class": "out"},
    "analysis.SpatialJoin": {"target_features": _LAYER, "join_features": _OTHER, "out_feature_class": "out"},
    "analysis.Near": {"in_features": _LAYER, "near_features": _OTHER},
    "management.CalculateField": {"in_table": _LAYER, "field": "total", "expression": "!count! * 2"},
    "management.Append": {"inputs": _LAYER, "target": _OTHER},
    "management.Merge": {"inputs": [_LAYER, _OTHER], "output": "out"},
    "management.Dissolve": {"in_features": _LAYER, "out_feature_class": "out"},
    "management.Project": {"in_dataset": _LAYER, "out_dataset": "out", "out_coor_system": 3857},
}
_RASTER = b"geotiff"
_POINTS = {"type": "FeatureCollection", "features": []}
_RASTER_CALLS: dict[str, dict[str, Any]] = {
    "sa.Slope": {"in_raster": _RASTER},
    "sa.Aspect": {"in_raster": _RASTER},
    "sa.Hillshade": {"in_raster": _RASTER},
    "sa.Contour": {"in_raster": _RASTER, "interval": 10},
    "sa.Viewshed": {"in_raster": _RASTER, "observer_x": 1, "observer_y": 2},
    "sa.Roughness": {"in_raster": _RASTER},
    "sa.TPI": {"in_raster": _RASTER},
    "sa.TRI": {"in_raster": _RASTER},
    "sa.Clip": {"in_raster": _RASTER, "boundary": "AQ=="},
    "sa.Mosaic": {"in_rasters": [_RASTER, _RASTER]},
    "sa.Reclassify": {"in_raster": _RASTER, "remap": "1:2"},
    "sa.ProjectRaster": {"in_raster": _RASTER, "target_srid": 3857},
    "sa.Resample": {"in_raster": _RASTER, "cell_size": 5},
    "sa.RasterCalculator": {"expression": "A+B", "in_rasters": [_RASTER, _RASTER]},
    "sa.Idw": {"in_point_features": _POINTS},
    "sa.ZonalStatisticsAsTable": {"in_raster": _RASTER, "zones": _POINTS},
}
_CALLS = {**_LAYER_CALLS, **_RASTER_CALLS}
_RASTER_CHOICES = {
    "units": "radians", "resampling": "sharpest", "operator": "median", "data_type": "Complex64", "window_radius": 2,
    "statistics": "mean,median",
}

every_tool = pytest.mark.parametrize("tool", _CALLS)
every_layer_tool = pytest.mark.parametrize("tool", _LAYER_CALLS)


@pytest.fixture
def server() -> Mock:
    """A server that records every request."""

    server = Mock()
    honua_gp.configure(client=server.client, processes_client=server.processes)
    return server


def _function(tool: str) -> Callable[..., Any]:
    namespace, name = tool.split(".")
    return getattr(getattr(honua_gp, namespace), name)


def _refused(server: Mock, tool: str, *args: Any, **kwargs: Any) -> str:
    # A misused keyword-only signature is Python's own TypeError.
    with pytest.raises((honua_gp.HonuaGpConfigurationError, TypeError)) as raised:
        _function(tool)(*args, **kwargs)
    assert server.mock_calls == []
    return str(raised.value)


def _options_without_a_server_input() -> list[tuple[str, str]]:
    applied_before_submission = {
        ("management.CalculateField", "where_clause"),
        ("management.Append", "expression"),
    }
    return [
        (tool, option)
        for tool in _LAYER_CALLS
        for option in COMPAT[tool].positional_params
        if option not in COMPAT[tool].param_map
        and option not in _LAYER_CALLS[tool]
        and (tool, option) not in applied_before_submission
    ]


def _raster_choices() -> list[tuple[str, str]]:
    return [(tool, option) for tool in _RASTER_CALLS for option in COMPAT[tool].param_map if option in _RASTER_CHOICES]


def test_these_tests_call_every_process_tool() -> None:
    assert set(_CALLS) == {name for name, entry in COMPAT.items() if entry.backend in {"process", "raster"}}


@every_tool
def test_a_misspelled_keyword_is_refused(server: Mock, tool: str) -> None:
    for name in _CALLS[tool]:
        misspelled = {f"{key}s" if key == name else key: value for key, value in _CALLS[tool].items()}
        assert f"{name}s" in _refused(server, tool, **misspelled)
    assert "disolve" in _refused(server, tool, **_CALLS[tool], disolve="ALL")


@every_tool
def test_an_extra_positional_argument_is_refused(server: Mock, tool: str) -> None:
    accepted = COMPAT[tool].positional_params or tuple(_CALLS[tool])

    assert "positional argument" in _refused(server, tool, *_CALLS[tool].values(), *[None] * len(accepted))


@every_tool
def test_a_duplicated_argument_is_refused(server: Mock, tool: str) -> None:
    first = next(iter(_CALLS[tool]))

    assert "multiple values" in _refused(server, tool, _CALLS[tool][first], **_CALLS[tool])


@pytest.mark.parametrize(("tool", "option"), _options_without_a_server_input())
def test_an_option_with_no_effect_is_refused(server: Mock, tool: str, option: str) -> None:
    assert option in _refused(server, tool, **_LAYER_CALLS[tool], **{option: "UNKNOWN"})


@pytest.mark.parametrize(
    ("tool", "refusal"),
    [
        ("analysis.Buffer", ({"dissolve_option": "SOME"}, "NONE, ALL or LIST")),
        ("analysis.Buffer", ({"dissolve_field": "zone"}, "dissolve_option='LIST'")),
        ("analysis.Buffer", ({"dissolve_option": "NONE", "dissolve_field": "zone"}, "dissolve_option='LIST'")),
        ("analysis.Buffer", ({"dissolve_option": "ALL", "dissolve_field": "zone"}, "dissolve_option='LIST'")),
        ("analysis.Buffer", ({"dissolve_option": "LIST"}, "needs a dissolve_field")),
        ("analysis.Buffer", ({"dissolve_option": "LIST", "dissolve_field": [" ", None]}, "needs a dissolve_field")),
        ("analysis.SpatialJoin", ({"match_option": "WITHIN_A_DISTANCE", "search_radius": " "}, "search_radius")),
        ("analysis.SpatialJoin", ({"match_option": "NEARBY"}, "match_option")),
        ("analysis.SpatialJoin", ({"search_radius": "5 Meters"}, "WITHIN_A_DISTANCE")),
        ("analysis.SpatialJoin", ({"match_option": "INTERSECT", "search_radius": "5 Meters"}, "WITHIN_A_DISTANCE")),
    ],
)
def test_a_choice_that_cannot_apply_is_refused(server: Mock, tool: str, refusal: tuple[dict[str, Any], str]) -> None:
    options, message = refusal
    assert message in _refused(server, tool, **_LAYER_CALLS[tool], **options)


@pytest.mark.parametrize("srid", [0, -1])
def test_an_impossible_spatial_reference_is_refused(server: Mock, srid: int) -> None:
    assert "out_coor_system" in _refused(
        server, "management.Project", **{**_LAYER_CALLS["management.Project"], "out_coor_system": srid}
    )


@pytest.mark.parametrize("tool", ["analysis.Buffer", "analysis.SpatialJoin", "management.CalculateField",
                                  "management.Dissolve"])
def test_a_where_clause_that_is_not_text_is_refused(server: Mock, tool: str) -> None:
    assert "where_clause" in _refused(server, tool, **_LAYER_CALLS[tool], where_clause=["STATUS = 'open'"])


@pytest.mark.parametrize(("tool", "option"), _raster_choices())
def test_an_unknown_raster_choice_is_refused(server: Mock, tool: str, option: str) -> None:
    value = _RASTER_CHOICES[option]
    server_name = COMPAT[tool].param_map[option]

    assert server_name in _refused(server, tool, **_RASTER_CALLS[tool], **{option: value})
    assert server_name in _refused(server, tool, **_RASTER_CALLS[tool], parameters={server_name: value})


@pytest.mark.parametrize("tool", _RASTER_CALLS)
def test_a_raster_parameter_given_twice_is_refused(server: Mock, tool: str) -> None:
    for option, server_name in COMPAT[tool].param_map.items():
        call = {**_RASTER_CALLS[tool], option: 1, "parameters": {server_name: 2}}
        assert "more than once" in _refused(server, tool, **call)
    for carrier in ("source", "layerId", "rasterId", "sources", "points", "zones"):
        message = _refused(server, tool, **_RASTER_CALLS[tool], parameters={carrier: "other"})
        assert carrier in message


@every_layer_tool
def test_a_refused_argument_is_audited(server: Mock, tool: str, _isolated_audit_dir: Path) -> None:
    _refused(server, tool, **_LAYER_CALLS[tool], disolve="ALL")

    (log,) = _isolated_audit_dir.rglob("*.jsonl")
    (line,) = log.read_text(encoding="utf-8").splitlines()
    assert json.loads(line)["function"].endswith(tool)
