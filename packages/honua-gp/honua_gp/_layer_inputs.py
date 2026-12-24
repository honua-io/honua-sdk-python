"""Keep a tool that sends a layer's id inside the filter and the selection of that layer."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from honua_sdk._geoprocessing_filter import process_filter

from ._errors import HonuaGpConfigurationError
from ._layer_reads import layer_alias
from ._session import HonuaSession

_SERVER_WHERE_LIMIT = 4000
"""The longest ``where`` input, in characters, that honua-server's processes accept."""


def input_filter(param: str, bound: Mapping[str, Any], *, session: HonuaSession) -> dict[str, str]:
    """Process inputs that keep a server process inside the layer's filter, selection and ``where_clause``."""

    value = bound.get(param)
    alias = layer_alias(value, session=session)
    try:
        where = process_filter(alias.where if alias is not None else None, bound.get("where_clause"))
    except ValueError as exc:
        raise HonuaGpConfigurationError(f"{param}={value!r}: {exc}") from exc
    if where and len(where) > _SERVER_WHERE_LIMIT:
        raise HonuaGpConfigurationError(
            f"{param}={value!r} has a filter of {len(where):,} characters, and the server accepts at most "
            f"{_SERVER_WHERE_LIMIT:,}. Shorten it."
        )
    inputs = {"where": where} if where else {}
    selected = alias.visible_ids if alias is not None else None
    if selected is None:
        return inputs
    if not selected:
        raise HonuaGpConfigurationError(
            f"{param}={value!r} has no selected features, and honua-server would run on every feature. "
            "Select at least one feature, or pass the whole layer."
        )
    return {**inputs, "objectIds": ",".join(str(object_id) for object_id in sorted(selected))}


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
