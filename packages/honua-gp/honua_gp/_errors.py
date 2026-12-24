"""ExecuteError-shaped exception hierarchy for the honua-gp shim.

Customer scripts that catch ``ExecuteError`` continue to work; the
top-level ``honua_gp.ExecuteError`` aliases this class so the legacy
``except ExecuteError:`` idiom catches every shim failure.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from honua_sdk._redaction import redact_text
from honua_sdk.errors import HonuaError

BACKEND_ERRORS: tuple[type[BaseException], ...] = (
    HonuaError,
    RuntimeError,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    OSError,
)


@dataclass(frozen=True)
class ErrorWrapOptions:
    """Optional message detail and caught exception types for :func:`wrap_execute_error`."""

    detail: str | None = None
    caught: tuple[type[BaseException], ...] = (Exception,)


class ExecuteError(Exception):
    """Top-level shim error, shaped like ``ExecuteError``.

    Carries the original ``honua_sdk`` / ``honua_admin`` cause where one
    exists so callers can drill into the underlying transport or capability
    failure without re-raising.
    """

    def __init__(
        self,
        message: str,
        *,
        function: str | None = None,
        error_kind: str | None = None,
        compat_anchor: str | None = None,
        cause: BaseException | None = None,
    ) -> None:
        super().__init__(redact_text(message))
        self.function = function
        self.error_kind = error_kind or "execute_error"
        self.compat_anchor = compat_anchor
        if cause is not None:
            self.__cause__ = cause

    def to_dict(self) -> dict[str, Any]:
        return {
            "message": str(self),
            "function": self.function,
            "errorKind": self.error_kind,
            "compatAnchor": self.compat_anchor,
        }


class ExecuteWarning(UserWarning):
    """Soft-warning variant for shim deviations that did not abort the call."""


class HonuaGpUnsupportedError(ExecuteError):
    """Raised when a shim function is intentionally stubbed.

    Stubs carry an anchor link to the compatibility matrix entry and, when
    available, the recommended honua-sdk-python replacement call.
    """

    def __init__(
        self,
        function: str,
        *,
        compat_anchor: str,
        replacement_hint: str | None = None,
    ) -> None:
        suffix_parts: list[str] = []
        if replacement_hint:
            suffix_parts.append(f"Suggested replacement: {replacement_hint}")
        suffix = (" " + " ".join(suffix_parts)) if suffix_parts else ""
        super().__init__(
            f"{function} is not implemented by honua-gp. See {compat_anchor}.{suffix}",
            function=function,
            error_kind="unsupported",
            compat_anchor=compat_anchor,
        )
        self.replacement_hint = replacement_hint


class HonuaGpConfigurationError(ExecuteError):
    """Raised when the shim is invoked without a configured Honua client."""

    def __init__(self, message: str) -> None:
        super().__init__(message, error_kind="configuration")


class HonuaGpResolveError(ExecuteError):
    """Raised when a workspace path cannot be resolved to a Honua source."""

    def __init__(self, path: str, *, hint: str | None = None) -> None:
        message = f"Could not resolve workspace path {path!r} to a Honua source."
        if hint:
            message = f"{message} {hint}"
        super().__init__(message, error_kind="resolve")
        self.path = path


@contextmanager
def wrap_execute_error(
    qualified: str,
    *,
    compat_anchor: str | None = None,
    options: ErrorWrapOptions | None = None,
) -> Iterator[None]:
    """Wrap backend errors into ``ExecuteError`` while preserving the original cause."""
    opts = options or ErrorWrapOptions()
    try:
        yield
    except (ExecuteError, HonuaGpConfigurationError, HonuaGpResolveError):
        raise
    except opts.caught as exc:
        prefix = f"{qualified} {opts.detail}" if opts.detail else f"{qualified} failed"
        raise ExecuteError(
            f"{prefix}: {exc}",
            function=qualified,
            error_kind=exc.__class__.__name__,
            compat_anchor=compat_anchor,
            cause=exc,
        ) from exc


class HonuaGpLayerNameError(ExecuteError):
    """Raised when the server cannot take the name of a layer, so a process could not be told which layer to read."""

    def __init__(self, function: str, *, layers: str, compat_anchor: str | None) -> None:
        super().__init__(
            f"{function} was not run: this honua-server does not accept the name of a layer ({layers}) as a process "
            "input, and a client cannot see the id that it does accept. Upgrade the server. See "
            "https://github.com/honua-io/honua-server/issues/12131.",
            function=function,
            error_kind="layer_name",
            compat_anchor=compat_anchor,
        )


__all__ = [
    "BACKEND_ERRORS",
    "ErrorWrapOptions",
    "ExecuteError",
    "ExecuteWarning",
    "HonuaGpConfigurationError",
    "HonuaGpLayerNameError",
    "HonuaGpResolveError",
    "HonuaGpUnsupportedError",
    "wrap_execute_error",
]
