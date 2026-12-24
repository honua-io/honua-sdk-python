"""Printing of dataclasses that may hold credentials."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import fields
from typing import Any, TypeVar

import httpx

from ._redaction import REDACTED, is_credential_header, redact_document

_DataclassT = TypeVar("_DataclassT")
_PAIR = 2


def print_without_credentials(cls: type[_DataclassT]) -> type[_DataclassT]:
    """Class decorator for a dataclass that may hold credentials: mask them wherever it is printed."""

    def masked_repr(self: Any) -> str:
        values = {field.name: getattr(self, field.name) for field in fields(self) if field.repr}
        shown = redact_document({name: _without_named_credentials(name, value) for name, value in values.items()}).value
        return f"{type(self).__qualname__}({', '.join(f'{name}={value!r}' for name, value in shown.items())})"

    cls.__repr__ = masked_repr  # type: ignore[method-assign]
    return cls


def _without_named_credentials(field_name: str, value: Any) -> Any:
    """Mask the headers in *value*, which may be a mapping or name and value pairs."""
    if isinstance(value, httpx.URL):
        return str(value)
    if isinstance(value, Mapping) and field_name.endswith("headers"):
        return {name: _header_value(name, item) for name, item in value.items()}
    if isinstance(value, list | tuple) and all(isinstance(item, tuple) and len(item) == _PAIR for item in value):
        return [(name, _header_value(name, item)) for name, item in value]
    return value


def _header_value(name: Any, value: Any) -> Any:
    return REDACTED if isinstance(name, str) and is_credential_header(name) else value


__all__ = ["print_without_credentials"]
