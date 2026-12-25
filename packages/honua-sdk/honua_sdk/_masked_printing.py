"""Printing of dataclasses that may hold credentials or megabytes of data."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import fields
from itertools import islice
from reprlib import recursive_repr
from typing import Any, TypeVar

import httpx

from ._redaction import REDACTED, authorizes_a_request, is_credential_header, redact_document

_DataclassT = TypeVar("_DataclassT")
_PAIR = 2
_MAX_PRINTED_CHARACTERS = 50_000
_CHARACTERS_OF_AN_ITEM = 50
_ALWAYS_PRINTED_CHARACTERS = 200


def print_without_credentials(cls: type[_DataclassT]) -> type[_DataclassT]:
    """Class decorator for a dataclass that may hold credentials: mask them wherever it is printed.

    Long texts and lists are printed as their size, because masking takes seconds for megabytes. A text is never
    printed in part, which could show a part of a credential without the name that gives it away.
    """

    @recursive_repr()
    def masked_repr(self: Any) -> str:
        with _printout() as printout:
            values = {
                field.name: printout.shown(field.name, getattr(self, field.name))
                for field in fields(self)
                if field.repr
            }
            shown = redact_document(values).value
            return f"{type(self).__qualname__}({', '.join(f'{name}={value!r}' for name, value in shown.items())})"

    cls.__repr__ = masked_repr  # type: ignore[method-assign]
    return cls


class _Omitted:
    def __init__(self, size: int, unit: str) -> None:
        self._text = f"<{size:,} {unit}>"

    def __repr__(self) -> str:
        return self._text


class _Printout:
    """The room that is left for one printed object and all objects in it."""

    def __init__(self) -> None:
        self._room = _MAX_PRINTED_CHARACTERS

    def shown(self, field_name: str, value: Any) -> Any:
        """Mask the headers and parameters in *value*, which may be a mapping or name and value pairs."""
        if isinstance(value, httpx.URL):
            return self._text(str(value))
        if isinstance(value, (str, bytes, bytearray, memoryview)):
            return self._text(value if isinstance(value, str) else bytes(value))
        if isinstance(value, Mapping):
            holds_credential = _is_header_or_parameter if field_name.endswith("headers") else authorizes_a_request
            return self._mapping(value, holds_credential)
        if isinstance(value, (list, tuple)):
            return self._list(value)
        if isinstance(value, (set, frozenset)):
            return self._set(value)
        return value

    def _set(self, value: set[Any] | frozenset[Any]) -> set[Any] | frozenset[Any]:
        return type(value)(self._set_item(item) for item in self._list(list(value)))

    def _set_item(self, item: Any) -> Any:
        if isinstance(item, list):
            return tuple(self._set_item(part) for part in item)
        return item

    def _text(self, value: str | bytes) -> Any:
        if len(value) <= _ALWAYS_PRINTED_CHARACTERS or self._takes(len(value)):
            return value
        return _Omitted(len(value), "bytes" if isinstance(value, bytes) else "characters")

    def _mapping(self, value: Mapping[Any, Any], holds_credential: Callable[[str], bool]) -> dict[Any, Any]:
        printed: dict[Any, Any] = {}
        for name, item in value.items():
            if not self._takes(_CHARACTERS_OF_AN_ITEM):
                printed["..."] = _Omitted(len(value) - len(printed), "more")
                break
            printed[name] = self._member(str(name), item, holds_credential)
        return printed

    def _list(self, value: list[Any] | tuple[Any, ...]) -> list[Any]:
        items = list(islice(value, self._room // _CHARACTERS_OF_AN_ITEM))
        printed: list[Any] = []
        for item in items:
            if not self._takes(_CHARACTERS_OF_AN_ITEM):
                break
            if isinstance(item, tuple) and len(item) == _PAIR:
                name, member = item
                printed.append((name, self._member(str(name), member, _is_header_or_parameter)))
            else:
                printed.append(self.shown("", item))
        omitted = len(value) - len(printed)
        return [*printed, _Omitted(omitted, "more")] if omitted else printed

    def _member(self, name: str, value: Any, holds_credential: Callable[[str], bool]) -> Any:
        if value is None or isinstance(value, bool) or (isinstance(value, str) and not value):
            return value
        return REDACTED if holds_credential(name) else self.shown(name, value)

    def _takes(self, characters: int) -> bool:
        is_enough = characters <= self._room
        if is_enough:
            self._room -= characters
        return is_enough


_current: ContextVar[_Printout | None] = ContextVar("honua_sdk_printout", default=None)


@contextmanager
def _printout() -> Iterator[_Printout]:
    """The printout of the object that is being printed around this one, or a new one."""
    printout = _current.get() or _Printout()
    token = _current.set(printout)
    try:
        yield printout
    finally:
        _current.reset(token)


def _is_header_or_parameter(name: str) -> bool:
    return is_credential_header(name) or authorizes_a_request(name)


__all__ = ["print_without_credentials"]
