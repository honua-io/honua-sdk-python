"""Typed aggregation inputs for ``Source.statistics()``."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

StatisticType = Literal["count", "sum", "min", "max", "avg", "stddev", "var"]

_VALID_STATISTIC_TYPES = frozenset({"count", "sum", "min", "max", "avg", "stddev", "var"})


@dataclass(frozen=True, slots=True)
class StatisticSpec:
    """Typed specification for one summary statistic computed by the server."""

    field: str
    statistic_type: StatisticType
    out_field: str | None = None

    def __post_init__(self) -> None:
        if not self.field or not self.field.strip():
            raise ValueError("StatisticSpec.field must be a non-empty string.")
        normalized = self.statistic_type.strip().lower()
        if normalized not in _VALID_STATISTIC_TYPES:
            valid = ", ".join(sorted(_VALID_STATISTIC_TYPES))
            raise ValueError(f"Unsupported statistic_type {self.statistic_type!r}; expected one of: {valid}.")
        object.__setattr__(self, "field", self.field.strip())
        object.__setattr__(self, "statistic_type", normalized)
        if self.out_field is not None:
            cleaned_out = self.out_field.strip()
            if not cleaned_out:
                raise ValueError("StatisticSpec.out_field must be non-empty when provided.")
            object.__setattr__(self, "out_field", cleaned_out)

    @property
    def output_name(self) -> str:
        """Column name produced by this statistic."""
        return self.out_field or f"{self.statistic_type}_{self.field}"

    def to_dict(self) -> dict[str, str]:
        """Serialize to the GeoServices ``outStatistics`` wire entry."""
        return {
            "statisticType": self.statistic_type,
            "onStatisticField": self.field,
            "outStatisticFieldName": self.output_name,
        }


__all__ = ["StatisticSpec", "StatisticType"]
