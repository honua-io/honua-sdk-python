"""Recognise a credential among the headers or the metadata of a request."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from ._redaction import contains_credential, is_credential_header


def carry_credential(headers: Mapping[str, Any] | Iterable[tuple[str, Any]] | None) -> bool:
    """Return whether the name or the value of any of *headers* is a credential. Every transport asks this."""
    pairs = headers.items() if isinstance(headers, Mapping) else headers or ()
    return any(is_credential_header(name) or contains_credential(_header_value(value)) for name, value in pairs)


def _header_value(value: Any) -> str:
    return value.decode(errors="replace") if isinstance(value, bytes) else str(value)


__all__ = ["carry_credential"]
