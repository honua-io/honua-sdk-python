"""Caller-registered header names that carry credentials."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager

_LOCK = threading.Lock()
_COUNTS: dict[str, int] = {}
_MARKED: frozenset[str] = frozenset()


def _normalize_header_name(name: str) -> str:
    if not isinstance(name, str):
        raise ValueError("Credential header name must be a non-empty string.")
    normalized = name.strip().lower()
    if not normalized or any(ch in normalized for ch in "\r\n: \t"):
        raise ValueError(f"Invalid credential header name: {name!r}.")
    return normalized


def _increment(normalized: str) -> None:
    global _MARKED  # noqa: PLW0603 -- copy-on-write snapshot for lock-free reads
    with _LOCK:
        _COUNTS[normalized] = _COUNTS.get(normalized, 0) + 1
        _MARKED = frozenset(_COUNTS)


def _decrement(normalized: str) -> None:
    global _MARKED  # noqa: PLW0603 -- copy-on-write snapshot for lock-free reads
    with _LOCK:
        remaining = _COUNTS.get(normalized, 0) - 1
        if remaining <= 0:
            _COUNTS.pop(normalized, None)
        else:
            _COUNTS[normalized] = remaining
        _MARKED = frozenset(_COUNTS)


def mark_credential_header(name: str) -> None:
    """Mark *name* (case-insensitive) as a credential header for plain-HTTP refusal and redaction."""
    _increment(_normalize_header_name(name))


def unmark_credential_header(name: str) -> None:
    """Remove one caller mark registered for *name*."""
    _decrement(_normalize_header_name(name))


def is_marked_credential_header(name: str) -> bool:
    """Return whether a caller has marked *name* as a credential header."""
    return name.lower() in _MARKED


@contextmanager
def marked_credential_headers(*names: str) -> Iterator[None]:
    """Temporarily mark *names* as credential headers for the duration of the block."""
    normalized = [_normalize_header_name(name) for name in names]
    for item in normalized:
        _increment(item)
    try:
        yield
    finally:
        for item in normalized:
            _decrement(item)


__all__ = [
    "is_marked_credential_header",
    "mark_credential_header",
    "marked_credential_headers",
    "unmark_credential_header",
]
