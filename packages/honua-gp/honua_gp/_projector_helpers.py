"""Shared validation, output reservation, and metadata helpers for GP projectors."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from ._errors import HonuaGpConfigurationError, HonuaGpResolveError
from ._resolve import descriptor_mapping, resolve
from ._session import HonuaSession

HONUA_LAYER_URI_RE = re.compile(r"^honua://services/(?P<service>[^/]+)/(?P<layer>\d+)$")


def origin_from_descriptor(descriptor: dict[str, Any] | Any) -> str | None:
    """Build a ``honua://services/<service>/<layer>`` URI from a resolved descriptor."""

    locator = descriptor.get("locator") or {}
    service_id = locator.get("serviceId")
    layer_id = locator.get("layerId")
    if (
        isinstance(service_id, str)
        and service_id
        and isinstance(layer_id, int)
        and not isinstance(layer_id, bool)
    ):
        return f"honua://services/{service_id}/{layer_id}"
    return None


def layer_origin(value: Any, *, session: HonuaSession) -> str | None:
    """Return the ``honua://services/<service>/<layer>`` a tool input resolves to, if any."""

    try:
        descriptor = descriptor_mapping(resolve(value, session=session), session=session)
    except HonuaGpResolveError:
        return None
    return origin_from_descriptor(descriptor)


def layer_srid(origin: str | None, *, session: HonuaSession) -> int | None:
    """Read the spatial reference of a server layer from its FeatureServer metadata."""

    match = HONUA_LAYER_URI_RE.match(origin or "")
    client = session.client()
    if match is None or not hasattr(client, "feature_server"):
        return None
    schema = client.feature_server(match["service"]).schema(int(match["layer"]))
    srid = getattr(schema, "srid", None)
    return srid if isinstance(srid, int) and not isinstance(srid, bool) and srid > 0 else None


def combine_where(*clauses: Any) -> str | None:
    """Combine non-empty SQL WHERE clauses with ``AND``."""

    parts = [clause for clause in clauses if isinstance(clause, str) and clause.strip()]
    if len(parts) <= 1:
        return parts[0] if parts else None
    return " AND ".join(f"({part})" for part in parts)


def reserve_output(name: Any, *, session: HonuaSession, projected: Any) -> None:
    """Reserve a GP tool's named output ahead of submission without publishing an alias."""

    if not isinstance(name, str) or not name:
        return
    if not session.overwrite_output and session.get_layer(name) is not None:
        raise HonuaGpConfigurationError(
            f"Layer alias {name!r} already exists; set env.overwriteOutput = True to replace."
        )
    projected.output_name = name


def reject_if_set(label: str, value: Any, *, reason: str) -> None:
    """Reject a non-empty scripting-API parameter that the server process does not model."""

    if value is None:
        return
    if isinstance(value, str) and not value.strip():
        return
    if isinstance(value, (list, tuple, dict)) and len(value) == 0:
        return
    raise HonuaGpConfigurationError(f"{label}={value!r} is not supported by the shim; {reason}")


def reject_token(label: str, value: Any, *, spec: tuple[tuple[str, ...], str]) -> None:
    """Reject a string token parameter unless it matches one of the allowed default tokens."""

    allowed, reason = spec
    if value is None:
        return
    if isinstance(value, str) and value.strip().upper() in allowed:
        return
    raise HonuaGpConfigurationError(f"{label}={value!r} is not supported by the shim; {reason}")


def reject_flag(label: str, value: Any, *, expected: tuple[str, str, str, str]) -> None:
    """Reject a boolean or symbolic flag unless it matches the shim's modelled default."""

    default_kind, true_token, false_token, reason = expected
    if value is None:
        return
    default_bool = default_kind == "true"
    if isinstance(value, bool):
        is_default = value is default_bool
    elif isinstance(value, str):
        token = value.strip().upper()
        is_default = (token == true_token and default_bool) or (token == false_token and not default_bool)
    else:
        is_default = False
    if not is_default:
        raise HonuaGpConfigurationError(f"{label}={value!r} is not supported by the shim; {reason}")


def bind_named_args(
    qualified: str,
    param_order: tuple[str, ...],
    call_args: tuple[Sequence[Any], Mapping[str, Any]],
) -> dict[str, Any]:
    """Bind positional and keyword arguments against an ordered parameter signature."""

    args, kwargs = call_args
    if len(args) > len(param_order):
        raise HonuaGpConfigurationError(
            f"{qualified} accepts at most {len(param_order)} positional arguments; got {len(args)}."
        )
    bound: dict[str, Any] = {param_order[idx]: val for idx, val in enumerate(args)}
    for key, value in kwargs.items():
        if key not in param_order:
            raise HonuaGpConfigurationError(f"{qualified} got unexpected keyword argument {key!r}.")
        if key in bound:
            raise HonuaGpConfigurationError(f"{qualified} got multiple values for argument {key!r}.")
        bound[key] = value
    return bound


__all__ = [
    "HONUA_LAYER_URI_RE",
    "bind_named_args",
    "combine_where",
    "layer_origin",
    "layer_srid",
    "origin_from_descriptor",
    "reject_flag",
    "reject_if_set",
    "reject_token",
    "reserve_output",
]
