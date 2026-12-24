"""Every tool reads the distance a script writes the same way."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from _promoted_fakes import ROADS_URI, SAMPLE_LAYERS, STUDY_URI, fc_result, setup_session

import honua_gp
from honua_gp._output_artifact import OutputArtifact

_WGS84 = 4326
_UTM_10N_METRES = 32610
_NEW_YORK_SURVEY_FEET = 2263
_MICHIGAN_CENTRAL_INTERNATIONAL_FEET = 2252
_PRIVATE_SRID = 100001
_SURVEY_FOOT = 1200 / 3937
_METRES_PER_LAYER_UNIT = {_UTM_10N_METRES: 1.0, _NEW_YORK_SURVEY_FEET: _SURVEY_FOOT}

_POINT = {"type": "Feature", "geometry": {"type": "Point", "coordinates": [0, 0]}, "properties": {}}


def _buffer(distance: Any) -> Any:
    return honua_gp.analysis.Buffer("roads_lyr", "out", distance)


def _spatial_join(distance: Any) -> Any:
    return honua_gp.analysis.SpatialJoin(
        "roads_lyr", STUDY_URI, "out", match_option="WITHIN_A_DISTANCE", search_radius=distance
    )


def _select_by_location(distance: Any) -> Any:
    return honua_gp.management.SelectLayerByLocation("roads_lyr", "WITHIN_A_DISTANCE", STUDY_URI, distance)


def _near(distance: Any) -> Any:
    return honua_gp.analysis.Near("roads_lyr", STUDY_URI, distance)


_TOOLS: dict[str, Callable[[Any], Any]] = {
    "Buffer": _buffer,
    "SpatialJoin": _spatial_join,
    "SelectLayerByLocation": _select_by_location,
    "Near": _near,
}
every_tool = pytest.mark.parametrize("tool", _TOOLS)


def _submit(tool: str, distance: Any, srid: int) -> dict[str, Any]:
    """Run one tool and return the distance inputs that reached the server."""

    client, processes = setup_session(SAMPLE_LAYERS, fc_result([_POINT]), layer_srids={0: srid, 1: srid})
    honua_gp.management.MakeFeatureLayer(ROADS_URI, "roads_lyr")
    client.queries.clear()
    try:
        _TOOLS[tool](distance)
    except honua_gp.HonuaGpConfigurationError:
        assert processes.calls == []
        assert client.queries == []
        raise
    if tool == "SelectLayerByLocation":
        return next(query["spatial_filter"] for query in client.queries if "spatial_filter" in query)
    return processes.calls[0][1]["inputs"]


def _metres(tool: str, distance: Any, srid: int) -> float:
    """The length in metres that the server reads from the submitted inputs."""

    sent = _submit(tool, distance, srid)
    if tool == "SpatialJoin":
        return sent["distance"]
    if tool == "Near":
        return sent["searchRadius"] * _METRES_PER_LAYER_UNIT.get(srid, 1.0)
    return sent["distance"] * {"meters": 1, "kilometers": 1000, "feet": 0.3048, "miles": 1609.344}[
        sent.get("unit") or sent["units"]
    ]


@every_tool
@pytest.mark.parametrize("srid", [_WGS84, _UTM_10N_METRES, _NEW_YORK_SURVEY_FEET])
@pytest.mark.parametrize(
    "length",
    [
        *((f"2 {unit}", 2.0) for unit in ("Meters", "meter", "M")),
        *((f"2 {unit}", 2000.0) for unit in ("Kilometers", "kilometer", "KM")),
        *((f"2 {unit}", 0.6096) for unit in ("Feet", "foot", "ft")),
        *(
            (f"2 {unit}", 2 * _SURVEY_FOOT)
            for unit in (
                "Foot_US", "Feet_US", "SurveyFeet", "SurveyFoot", "Survey_Feet", "Survey_Foot", "Survey Feet",
                "USSurveyFeet", "USSurveyFoot", "US_Survey_Feet", "US_Survey_Foot", "US Survey Feet",
            )
        ),
        *((f"2 {unit}", 3218.688) for unit in ("Miles", "mile", "mi", "Miles_Int")),
        *((f"2 {unit}", 1.8288) for unit in ("Yards", "yard", "yd")),
        *(
            (f"2 {unit}", 3704.0)
            for unit in ("NauticalMiles", "NauticalMile", "Nautical_Miles", "Nautical_Mile", "Nautical Miles", "nmi")
        ),
    ],
    ids=lambda length: length[0],
)
def test_every_unit_means_the_same_length_in_every_tool(tool: str, srid: int, length: tuple[str, float]) -> None:
    distance, metres = length
    assert _metres(tool, distance, srid) == pytest.approx(metres, rel=3e-6)


@every_tool
@pytest.mark.parametrize("distance", [25, 25.0, "25"])
@pytest.mark.parametrize("srid", _METRES_PER_LAYER_UNIT)
def test_a_bare_number_is_in_the_layers_unit(tool: str, distance: Any, srid: int) -> None:
    assert _metres(tool, distance, srid) == pytest.approx(25 * _METRES_PER_LAYER_UNIT[srid], rel=3e-6)


@pytest.mark.parametrize("srid", [_NEW_YORK_SURVEY_FEET, _MICHIGAN_CENTRAL_INTERNATIONAL_FEET])
def test_a_bare_number_on_a_feet_layer_is_submitted_in_feet(srid: int) -> None:
    buffer = _submit("Buffer", 25, srid)
    selection = _submit("SelectLayerByLocation", 25, srid)

    assert (buffer["distance"], buffer["unit"]) == (25, "feet")
    assert (selection["distance"], selection["units"]) == (25, "feet")
    assert _submit("Near", 25, srid)["searchRadius"] == 25


@every_tool
@pytest.mark.parametrize("srid", [_WGS84, _PRIVATE_SRID, 0])
def test_a_bare_number_needs_a_unit_when_the_layer_has_no_linear_unit(tool: str, srid: int) -> None:
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="Write the unit"):
        _submit(tool, 25, srid)


@every_tool
@pytest.mark.parametrize(
    "distance",
    [
        -1, "-5 Meters", float("inf"), float("-inf"), "inf Meters", "1e400 Meters", "1e308 Kilometers", 10**400,
        float("nan"), "nan Meters", "10 Parsecs", "10 DecimalDegrees", "abc Meters", "Meters", True, {}, [25],
    ],
    ids=lambda value: repr(value)[:20],
)
def test_a_distance_no_tool_accepts(tool: str, distance: Any) -> None:
    with pytest.raises(honua_gp.HonuaGpConfigurationError):
        _submit(tool, distance, _UTM_10N_METRES)


@pytest.mark.parametrize("tool", ["SpatialJoin", "SelectLayerByLocation"])
def test_within_a_distance_needs_more_than_zero(tool: str) -> None:
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="zero|positive"):
        _submit(tool, "0 Meters", _UTM_10N_METRES)


@pytest.mark.parametrize("radius", [None, "", " ", 0, "0 Feet"])
def test_near_without_a_radius_is_unbounded(radius: Any) -> None:
    assert "searchRadius" not in _submit("Near", radius, _UTM_10N_METRES)


def test_a_radius_too_long_for_the_layers_unit_is_refused() -> None:
    setup_session(SAMPLE_LAYERS, layer_srids={0: _NEW_YORK_SURVEY_FEET, 1: _NEW_YORK_SURVEY_FEET})
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="too long"):
        honua_gp.analysis.Near(ROADS_URI, STUDY_URI, "1e308 Meters")


def test_a_blank_radius_is_no_radius_in_a_spatial_join() -> None:
    _, processes = setup_session(SAMPLE_LAYERS, fc_result([_POINT]))
    honua_gp.analysis.SpatialJoin(ROADS_URI, STUDY_URI, "out", match_option="INTERSECT", search_radius="")
    assert "distance" not in processes.calls[0][1]["inputs"]


def test_a_layer_whose_name_is_a_number_has_its_own_unit() -> None:
    _, processes = setup_session(SAMPLE_LAYERS, fc_result([_POINT]), layer_srids={1: _NEW_YORK_SURVEY_FEET})
    honua_gp.management.MakeFeatureLayer(STUDY_URI, "0")

    honua_gp.analysis.Buffer("0", "out", 5)

    assert processes.calls[0][1]["inputs"] == {
        "layerId": "test_service/1", "distance": 5.0, "unit": "feet", "dissolve": False,
    }


def test_a_job_result_of_unknown_unit_needs_a_unit_without_a_data_client() -> None:
    session = honua_gp.get_session()
    artifact = OutputArtifact(function="analysis.Clip", job_id="job-1", output_id="outputFeatureLayer", features=())
    session.register_layer(honua_gp.LayerAlias(name="clipped", source=artifact.source, output=artifact))
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="Write the unit"):
        honua_gp.analysis.Near("clipped", STUDY_URI, 25)


def test_near_cannot_convert_a_radius_for_a_layer_of_unknown_unit() -> None:
    setup_session(SAMPLE_LAYERS, layer_srids={0: _PRIVATE_SRID, 1: _PRIVATE_SRID})
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="unit honua_gp knows"):
        honua_gp.analysis.Near(ROADS_URI, STUDY_URI, "25 Meters")


def test_a_bare_number_uses_the_unit_of_a_job_result() -> None:
    _, processes = setup_session(
        SAMPLE_LAYERS,
        fc_result([_POINT]),
        fc_result([_POINT]),
        layer_srids={0: _NEW_YORK_SURVEY_FEET, 1: _NEW_YORK_SURVEY_FEET},
    )
    honua_gp.analysis.Buffer(ROADS_URI, "buffered", "25 Feet")

    honua_gp.analysis.Near("buffered", STUDY_URI, 40)

    assert processes.calls[1][1]["inputs"]["searchRadius"] == 40
