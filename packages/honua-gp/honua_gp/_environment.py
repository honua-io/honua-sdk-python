"""Refuse the environment settings that would change a tool's output but that the server process cannot apply."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from ._errors import HonuaGpConfigurationError
from ._session import HonuaSession

_VECTOR_SETTINGS = ("outputCoordinateSystem", "extent", "XYTolerance", "XYResolution")
_RASTER_SETTINGS = ("outputCoordinateSystem", "extent", "mask", "cellSize", "snapRaster")
_DEFAULT_KEYWORDS: Mapping[str, str] = {"extent": "DEFAULT", "cellSize": "MAXOF"}
"""The keyword of each setting that asks for what a tool does anyway."""

_VECTOR_REASON = "the server returns the output in the input layer's spatial reference and extent"
_RASTER_REASON = (
    "the server chooses the area, cells and coordinate system of the output from the input. Use sa.Clip, sa.Resample "
    "or sa.ProjectRaster on the input or the result instead"
)


def _is_unset(name: str, value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().upper() in ("", _DEFAULT_KEYWORDS.get(name, ""))
    return value is None


def _requested(names: Iterable[str], session: HonuaSession) -> dict[str, Any]:
    """The settings among *names* that ask for something other than what a tool does anyway."""

    settings = {**session.extra_env_options, "outputCoordinateSystem": session.output_coordinate_system}
    return {name: settings[name] for name in names if not _is_unset(name, settings.get(name))}


def _refuse(qualified: str, requested: Mapping[str, Any], reason: str) -> None:
    for name, value in requested.items():
        raise HonuaGpConfigurationError(
            f"{qualified} does not apply env.{name}={value!r}; {reason}. Clear the environment setting."
        )


def check_vector_environment(qualified: str, *, session: HonuaSession) -> None:
    settings = list(_VECTOR_SETTINGS)
    if qualified == "management.Project":
        # Project takes its output coordinate system from out_coor_system, as the scripting API does.
        settings.remove("outputCoordinateSystem")
        settings.append("geographicTransformations")
    _refuse(qualified, _requested(settings, session), _VECTOR_REASON)


_RASTER_ARGUMENTS: Mapping[str, str] = {
    "sa.ProjectRaster": "outputCoordinateSystem",
    "sa.Resample": "cellSize",
}
"""The setting that a tool takes as an argument of its own, which wins over the environment."""


def check_raster_environment(qualified: str, *, session: HonuaSession) -> None:
    settings = [name for name in _RASTER_SETTINGS if name != _RASTER_ARGUMENTS.get(qualified)]
    _refuse(qualified, _requested(settings, session), _RASTER_REASON)


__all__ = ["check_raster_environment", "check_vector_environment"]
