"""Shared validation, output reservation, and metadata helpers for GP projectors."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ._errors import HonuaGpConfigurationError, HonuaGpResolveError
from ._layer_fields import LayerField, fields_of_schema
from ._resolve import locate_layer, resolve
from ._session import HonuaSession


@dataclass(frozen=True)
class TokenRule:
    """Allowed token values and refusal reason for ``reject_token``."""

    allowed: tuple[str, ...]
    reason: str


@dataclass(frozen=True)
class FlagRule:
    """Default polarity, symbolic tokens, and refusal reason for ``reject_flag``."""

    default_kind: str
    true_token: str
    false_token: str
    reason: str

HONUA_LAYER_URI_RE = re.compile(r"^honua://services/(?P<service>[^/]+)/(?P<layer>\d+)$")


def layer_origin(value: Any, *, session: HonuaSession) -> str | None:
    """Return the ``honua://services/<service>/<layer>`` a tool input resolves to, if any."""

    try:
        return locate_layer(resolve(value, session=session), session=session).uri
    except HonuaGpResolveError:
        return None


def _layer_schema(origin: str | None, *, session: HonuaSession) -> Any:
    match = HONUA_LAYER_URI_RE.match(origin or "")
    if match is None:
        return None
    client = session.client()
    if not hasattr(client, "feature_server"):
        return None
    return client.feature_server(match["service"]).schema(int(match["layer"]))


def layer_srid(origin: str | None, *, session: HonuaSession) -> int | None:
    """Read the spatial reference of a server layer from its FeatureServer metadata."""

    srid = getattr(_layer_schema(origin, session=session), "srid", None)
    return srid if isinstance(srid, int) and not isinstance(srid, bool) and srid > 0 else None


def layer_fields(value: Any, *, session: HonuaSession) -> tuple[LayerField, ...]:
    """The fields of the server layer a tool input names, refusing a layer whose fields are not known."""

    fields = fields_of_schema(_layer_schema(layer_origin(value, session=session), session=session))
    if not fields:
        raise HonuaGpConfigurationError(
            f"The server does not list the fields of {value!r}. Name the layer with its service, such as "
            "'honua://services/<service>/<layer>'."
        )
    return fields


def layer_endpoint(value: Any, *, session: HonuaSession) -> tuple[Any, int]:
    """The feature service client and the index in it of the server layer a tool input names."""

    match = HONUA_LAYER_URI_RE.match(layer_origin(value, session=session) or "")
    if match is None:
        raise HonuaGpConfigurationError(f"The server does not say in which service {value!r} is.")
    return session.client().feature_server(match["service"]), int(match["layer"])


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


def reject_token(label: str, value: Any, *, rule: TokenRule) -> None:
    """Reject a string token parameter unless it matches one of the allowed default tokens."""

    if value is None:
        return
    if isinstance(value, str) and value.strip().upper() in rule.allowed:
        return
    raise HonuaGpConfigurationError(f"{label}={value!r} is not supported by the shim; {rule.reason}")


def reject_flag(label: str, value: Any, *, rule: FlagRule) -> None:
    """Reject a boolean or symbolic flag unless it matches the shim's modelled default."""

    if value is None:
        return
    default_bool = rule.default_kind == "true"
    if isinstance(value, bool):
        is_default = value is default_bool
    elif isinstance(value, str):
        token = value.strip().upper()
        is_default = (token == rule.true_token and default_bool) or (
            token == rule.false_token and not default_bool
        )
    else:
        is_default = False
    if not is_default:
        raise HonuaGpConfigurationError(f"{label}={value!r} is not supported by the shim; {rule.reason}")


@dataclass(frozen=True, slots=True)
class CallArgs:
    """Positional and keyword arguments forwarded to ``bind_named_args``."""

    args: Sequence[Any]
    kwargs: Mapping[str, Any]


def bind_named_args(
    qualified: str,
    param_order: tuple[str, ...],
    call_args: CallArgs,
) -> dict[str, Any]:
    """Bind positional and keyword arguments against an ordered parameter signature."""

    args, kwargs = call_args.args, call_args.kwargs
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
    "CallArgs",
    "FlagRule",
    "TokenRule",
    "bind_named_args",
    "combine_where",
    "layer_fields",
    "layer_origin",
    "layer_srid",
    "reject_flag",
    "reject_if_set",
    "reject_token",
    "reserve_output",
]
