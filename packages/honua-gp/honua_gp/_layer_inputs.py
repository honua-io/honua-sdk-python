"""Keep a tool that sends a layer's id inside the filter and the selection of that layer."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ._errors import HonuaGpConfigurationError
from ._layer_reads import layer_alias, open_layer
from ._projector_helpers import combine_where
from ._session import HonuaSession

_SERVER_WHERE_LIMIT = 4000
"""The longest ``where`` input, in characters, that honua-server's processes accept."""


def input_filter(param: str, bound: Mapping[str, Any], *, session: HonuaSession) -> str | None:
    """SQL filter that keeps a server process inside the layer's filter, selection and ``where_clause``."""

    value, where_clause = bound.get(param), bound.get("where_clause")
    alias = layer_alias(value, session=session)
    selected = alias.visible_ids if alias is not None else None
    if alias is None or selected is None:
        where = combine_where(alias and alias.where, where_clause)
        cause, remedy = "a filter", "Shorten it."
    else:
        where = combine_where(open_layer(value, session=session).as_where(), where_clause)
        cause = f"{len(selected)} selected features, which this tool sends as a filter"
        remedy = "Select fewer features, or make a layer with a where_clause instead."
    if where and len(where) > _SERVER_WHERE_LIMIT:
        raise HonuaGpConfigurationError(
            f"{param}={value!r} has {cause} of {len(where):,} characters, and the server accepts at most "
            f"{_SERVER_WHERE_LIMIT:,}. {remedy}"
        )
    return where


def reject_limited_input(label: str, value: Any, *, session: HonuaSession) -> None:
    """Refuse a layer with a filter or a selection as an input the process cannot filter."""

    alias = layer_alias(value, session=session)
    if alias is None or (not alias.where and alias.visible_ids is None):
        return
    limit = f"the filter {alias.where!r}" if alias.where else "a selection"
    raise HonuaGpConfigurationError(
        f"{label}={value!r} has {limit}, but honua-server's process cannot filter that input, so the "
        "tool would run on every feature. Pass a layer without a filter or selection."
    )


__all__ = ["input_filter", "reject_limited_input"]
