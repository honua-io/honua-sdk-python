"""Read the linear distances that scripts pass to tools."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from numbers import Real
from typing import Any

from ._crs_unit_codes import DEGREE_CODES, FOOT_CODES, METRE_CODES, US_SURVEY_FOOT_CODES
from ._errors import HonuaGpConfigurationError


@dataclass(frozen=True)
class LinearUnit:
    label: str
    metres: float
    server_name: str | None = None
    """The name honua-server knows the unit by; ``None`` when it must be sent in metres."""


METRES = LinearUnit("Meters", 1.0, "meters")
_FEET = LinearUnit("Feet", 0.3048, "feet")
# honua-server has one foot. A survey foot is 2 parts per million longer, so the number is sent unchanged.
_SURVEY_FEET = LinearUnit("SurveyFeet", 1200.0 / 3937.0, "feet")

_ALIASES_BY_UNIT: dict[LinearUnit, tuple[str, ...]] = {
    METRES: ("meters", "meter", "m"),
    LinearUnit("Kilometers", 1000.0, "kilometers"): ("kilometers", "kilometer", "km"),
    _FEET: ("feet", "foot", "ft"),
    _SURVEY_FEET: ("feetus", "footus", "surveyfeet", "surveyfoot", "ussurveyfeet", "ussurveyfoot"),
    LinearUnit("Miles", 1609.344, "miles"): ("miles", "mile", "mi", "milesint"),
    LinearUnit("Yards", 0.9144): ("yards", "yard", "yd"),
    LinearUnit("NauticalMiles", 1852.0): ("nauticalmiles", "nauticalmile", "nmi"),
}
_UNITS = {alias: unit for unit, aliases in _ALIASES_BY_UNIT.items() for alias in aliases}
_SUPPORTED = ", ".join(unit.label for unit in _ALIASES_BY_UNIT)


@dataclass(frozen=True)
class Distance:
    magnitude: float
    unit: LinearUnit

    def in_unit(self, unit: LinearUnit) -> float:
        if unit == self.unit:
            return self.magnitude
        converted = self.magnitude * self.unit.metres / unit.metres
        if not math.isfinite(converted):
            raise HonuaGpConfigurationError(f"{self.magnitude} {self.unit.label} is too long to send in {unit.label}.")
        return converted

    def for_server(self) -> tuple[float, str]:
        """The number and unit name to send to a process or query that takes both."""

        if self.unit.server_name is None:
            return self.in_unit(METRES), "meters"
        return self.magnitude, self.unit.server_name


def _lists_code(ranges: str, srid: int) -> bool:
    for span in ranges.split():
        first, _, last = span.partition("-")
        if int(first) <= srid <= int(last or first):
            return True
    return False


def measures_degrees(srid: int | None) -> bool:
    return srid is not None and _lists_code(DEGREE_CODES, srid)


def linear_unit(srid: int | None) -> LinearUnit | None:
    """The unit a layer's coordinates are measured in; ``None`` for degrees or an unknown unit."""

    if srid is None:
        return None
    for ranges, unit in ((METRE_CODES, METRES), (FOOT_CODES, _FEET), (US_SURVEY_FOOT_CODES, _SURVEY_FEET)):
        if _lists_code(ranges, srid):
            return unit
    return None


def _split(label: str, value: Any) -> tuple[Any, str]:
    if isinstance(value, Real) and not isinstance(value, bool):
        return value, ""
    if not isinstance(value, str) or not value.strip():
        raise HonuaGpConfigurationError(f"{label}={value!r} must be a number or a distance such as '25 Meters'.")
    number, *unit_words = value.split()
    return number, "".join(unit_words)


def parse_distance(label: str, value: Any, layer_srid: Callable[[], int | None]) -> Distance:
    """Read ``25`` or ``"25 Feet"``; a number on its own is in the layer's linear unit."""

    number, unit_name = _split(label, value)
    try:
        magnitude = float(number)
    except (ValueError, OverflowError) as exc:
        raise HonuaGpConfigurationError(f"{label}={value!r} does not start with a number.") from exc
    if not math.isfinite(magnitude) or magnitude < 0:
        raise HonuaGpConfigurationError(f"{label}={value!r} must be a finite distance of zero or more.")
    unit = _named_unit(label, unit_name) if unit_name else _layer_unit(f"{label}={value!r}", layer_srid())
    if not math.isfinite(magnitude * unit.metres):
        raise HonuaGpConfigurationError(f"{label}={value!r} must be a finite distance of zero or more.")
    return Distance(magnitude, unit)


def is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def parse_optional_distance(label: str, value: Any, layer_srid: Callable[[], int | None]) -> Distance | None:
    if is_blank(value):
        return None
    return parse_distance(label, value, layer_srid)


def _named_unit(label: str, name: str) -> LinearUnit:
    unit = _UNITS.get(name.lower().replace("_", ""))
    if unit is None:
        raise HonuaGpConfigurationError(f"{label} unit {name!r} is not supported; use one of: {_SUPPORTED}.")
    return unit


def _layer_unit(argument: str, srid: int | None) -> LinearUnit:
    unit = linear_unit(srid)
    if unit is not None:
        return unit
    reason = (
        f"the layer (EPSG:{srid}) is in degrees" if measures_degrees(srid)
        else "honua_gp does not know which unit the layer is in"
    )
    raise HonuaGpConfigurationError(f"{argument} has no unit, and {reason}. Write the unit, for example '25 Meters'.")


__all__ = [
    "METRES",
    "Distance",
    "LinearUnit",
    "is_blank",
    "linear_unit",
    "measures_degrees",
    "parse_distance",
    "parse_optional_distance",
]
