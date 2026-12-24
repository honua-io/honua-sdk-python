"""A raster tool refuses the environment settings that its server process cannot apply."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from _promoted_fakes import NumberedLayersClient, ScriptedProcesses

import honua_gp
from honua_gp._compat import COMPAT

RASTER = honua_gp.RasterReference.from_layer_id("elevation")
GEOTIFF = b"II*\x00geotiff"
ZONES = {"type": "FeatureCollection", "features": []}
TOOLS: dict[str, Callable[[], Any]] = {
    "sa.Slope": lambda: honua_gp.sa.Slope(RASTER),
    "sa.Aspect": lambda: honua_gp.sa.Aspect(RASTER),
    "sa.Hillshade": lambda: honua_gp.sa.Hillshade(RASTER),
    "sa.Contour": lambda: honua_gp.sa.Contour(RASTER, interval=10),
    "sa.Viewshed": lambda: honua_gp.sa.Viewshed(RASTER, observer_x=1, observer_y=2),
    "sa.Roughness": lambda: honua_gp.sa.Roughness(RASTER),
    "sa.TPI": lambda: honua_gp.sa.TPI(RASTER),
    "sa.TRI": lambda: honua_gp.sa.TRI(RASTER),
    "sa.Clip": lambda: honua_gp.sa.Clip(RASTER, boundary="AQEAAAA="),
    "sa.Mosaic": lambda: honua_gp.sa.Mosaic([GEOTIFF, GEOTIFF]),
    "sa.Reclassify": lambda: honua_gp.sa.Reclassify(RASTER, remap="0:1:5"),
    "sa.ProjectRaster": lambda: honua_gp.sa.ProjectRaster(RASTER, target_srid=3857),
    "sa.Resample": lambda: honua_gp.sa.Resample(RASTER, cell_size=5),
    "sa.RasterCalculator": lambda: honua_gp.sa.RasterCalculator("A+1", [GEOTIFF]),
    "sa.Idw": lambda: honua_gp.sa.Idw(ZONES),
    "sa.ZonalStatisticsAsTable": lambda: honua_gp.sa.ZonalStatisticsAsTable(RASTER, ZONES),
}
SETTINGS: dict[str, Any] = {
    "extent": "0 0 100 100",
    "mask": "study_area",
    "cellSize": 30,
    "snapRaster": "dem",
    "outputCoordinateSystem": 3857,
}
OWN_ARGUMENTS = {("sa.ProjectRaster", "outputCoordinateSystem"), ("sa.Resample", "cellSize")}


@pytest.fixture
def processes() -> ScriptedProcesses:
    transport = ScriptedProcesses({"outputRaster": {"kind": "Raster", "href": "https://example.test/out.tif"}})
    honua_gp.configure(client=NumberedLayersClient(), processes_client=transport)
    return transport


def test_every_raster_tool_is_covered() -> None:
    assert set(TOOLS) == {name for name, entry in COMPAT.items() if entry.backend == "raster"}


@pytest.mark.parametrize("setting", SETTINGS)
@pytest.mark.parametrize("tool", TOOLS)
def test_a_setting_is_refused_unless_the_tool_takes_it_as_an_argument(
    tool: str, setting: str, processes: ScriptedProcesses
) -> None:
    setattr(honua_gp.env, setting, SETTINGS[setting])
    if (tool, setting) in OWN_ARGUMENTS:
        TOOLS[tool]()
        assert len(processes.calls) == 1
        return
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match=rf"{tool} does not apply env\.{setting}"):
        TOOLS[tool]()
    assert processes.calls == []


@pytest.mark.parametrize(("setting", "value"), [("extent", "DEFAULT"), ("cellSize", "MAXOF"), ("mask", None), ("mask", "")])
def test_a_setting_that_asks_for_the_default_is_accepted(setting: str, value: Any, processes: ScriptedProcesses) -> None:
    setattr(honua_gp.env, setting, value)
    honua_gp.sa.Slope(RASTER)
    assert len(processes.calls) == 1
