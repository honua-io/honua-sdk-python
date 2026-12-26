"""Shared shim dispatch helpers for session-backed and stubbed tools."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from ._audit import _shape_of, record_call
from ._compat import COMPAT, FunctionEntry, anchor_for
from ._errors import (
    HonuaGpConfigurationError,
    HonuaGpUnsupportedError,
)
from ._projector_helpers import CallArgs, bind_named_args
from ._session import HonuaSession, get_session


def _entry_or_raise(qualified_name: str) -> FunctionEntry:
    entry = COMPAT.get(qualified_name)
    if entry is None:
        raise HonuaGpUnsupportedError(
            qualified_name,
            compat_anchor=anchor_for(qualified_name),
            replacement_hint="Function is not registered in the compatibility manifest.",
        )
    return entry


def raise_unsupported(
    qualified_name: str,
    *,
    args: Sequence[Any] = (),
    kwargs: Mapping[str, Any] | None = None,
    replacement_hint: str | None = None,
    compat_anchor: str | None = None,
) -> None:
    """Raise ``HonuaGpUnsupportedError`` and record an audit line."""

    entry = COMPAT.get(qualified_name)
    effective_hint: str | None
    if entry is None or entry.backend != "not_implemented":
        effective_hint = replacement_hint or "Function is not registered in the compatibility manifest."
    else:
        effective_hint = replacement_hint if replacement_hint is not None else entry.replacement_hint
    effective_anchor = compat_anchor or anchor_for(qualified_name)

    error = HonuaGpUnsupportedError(
        qualified_name,
        compat_anchor=effective_anchor,
        replacement_hint=effective_hint,
    )

    writer = None
    try:
        writer = get_session().audit_writer()
    except Exception:
        # Audit is observability; never let a session-bootstrap failure
        # mask the underlying unsupported-call signal.
        writer = None

    if writer is None:
        raise error
    with record_call(qualified_name, args=args, kwargs=kwargs or {}, writer=writer):
        raise error


def dispatch_session(
    qualified_name: str,
    handler: Callable[[HonuaSession, dict[str, Any]], Any],
    *args: Any,
    **kwargs: Any,
) -> Any:
    """Run a shim function whose backend is ``session``."""

    entry = _entry_or_raise(qualified_name)
    if entry.backend != "session":
        raise HonuaGpConfigurationError(
            f"dispatch_session invoked for {qualified_name} (backend={entry.backend})."
        )
    session = get_session()
    with record_call(qualified_name, args=args, kwargs=kwargs, writer=session.audit_writer()) as record:
        bound = bind_named_args(qualified_name, tuple(entry.param_map), CallArgs(args, kwargs))
        result = handler(session, bound)
        record["result_shape"] = _shape_of(result)
        return result


__all__ = [
    "dispatch_session",
    "raise_unsupported",
]
