"""Printing of dataclasses that may hold credentials."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import fields
from reprlib import recursive_repr
from typing import Any, TypeVar

import httpx

from ._redaction import REDACTED, authorizes_a_request, is_credential_header, redact_document

_DataclassT = TypeVar("_DataclassT")
_PAIR = 2


def print_without_credentials(cls: type[_DataclassT]) -> type[_DataclassT]:
    """Class decorator for a dataclass that may hold credentials: mask them wherever it is printed."""

    @recursive_repr()
    def masked_repr(self: Any) -> str:
        values = {field.name: getattr(self, field.name) for field in fields(self) if field.repr}
        shown = redact_document({name: _without_named_credentials(name, value) for name, value in values.items()}).value
        return f"{type(self).__qualname__}({', '.join(f'{name}={value!r}' for name, value in shown.items())})"

    cls.__repr__ = masked_repr  # type: ignore[method-assign]
    return cls


def _without_named_credentials(field_name: str, value: Any) -> Any:
    """Mask the headers and parameters in *value*, which may be a mapping or name and value pairs."""
    if isinstance(value, httpx.URL):
        return str(value)
    if isinstance(value, Mapping):
        holds_credential = _is_header_or_parameter if field_name.endswith("headers") else authorizes_a_request
        return {name: _shown_value(str(name), item, holds_credential) for name, item in value.items()}
    if isinstance(value, list | tuple):
        if value and all(isinstance(item, tuple) and len(item) == _PAIR for item in value):
            return [(name, _shown_value(str(name), item, _is_header_or_parameter)) for name, item in value]
        return [_without_named_credentials("", item) for item in value]
    return value


def _is_header_or_parameter(name: str) -> bool:
    return is_credential_header(name) or authorizes_a_request(name)


def _shown_value(name: str, value: Any, holds_credential: Callable[[str], bool]) -> Any:
    if value is None or isinstance(value, bool) or (isinstance(value, str) and not value):
        return value
    return REDACTED if holds_credential(name) else _without_named_credentials(name, value)


__all__ = ["print_without_credentials"]
