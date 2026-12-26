"""Shared helpers for ``Source.count()`` and ``Source.statistics()``."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from .errors import HonuaResponseError
from .models import Query, QueryFeature, Result, StatisticSpec


def build_count_query(where: str | None) -> Query:
    """Build a count-only query model for ``where``."""
    return Query(where=where, aggregation={"return_count_only": True})


def extract_count(source_id: str, result: Result[QueryFeature]) -> int:
    """Extract a validated integer count from ``result``."""
    if isinstance(result.total_count, int) and not isinstance(result.total_count, bool):
        return result.total_count
    raise HonuaResponseError(200, f"Source {source_id!r} count query returned no total_count.")


def build_statistics_query(
    stats: Sequence[StatisticSpec],
    *,
    group_by: str | Sequence[str] | None = None,
    where: str | None = None,
) -> Query:
    """Build a server-side summary statistics query model."""
    if not stats:
        raise ValueError("statistics() requires at least one StatisticSpec.")
    aggregation: dict[str, Any] = {"out_statistics": [spec.to_dict() for spec in stats]}
    if group_by is not None:
        aggregation["group_by"] = group_by
    return Query(where=where, aggregation=aggregation)
