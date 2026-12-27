"""Decide which page a paged read asks for next and when the read is complete.

The transport loops in :mod:`honua_sdk._async_page_walker` and its generated
sync form hold no paging rules of their own: every rule lives in :class:`PageWalk`.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Hashable, Iterable
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

from .errors import HonuaHttpError, HonuaIncompleteResultError

PageT = TypeVar("PageT")


@dataclass(frozen=True, slots=True)
class PageWindow:
    """The rows a caller asked for: page size, row limit and first row.

    ``start_key`` is the continuation key of the first page, for a server that
    could link back to it.
    """

    page_size: int
    limit: int | None = None
    start_offset: int = 0
    start_key: Hashable | None = None

    def __post_init__(self) -> None:
        if isinstance(self.page_size, bool) or not isinstance(self.page_size, int) or self.page_size <= 0:
            raise ValueError("page_size must be greater than zero.")
        if self.limit is not None and (
            isinstance(self.limit, bool) or not isinstance(self.limit, int) or self.limit < 0
        ):
            raise ValueError("limit must be non-negative. Leave it out to read every row.")
        if isinstance(self.start_offset, bool) or not isinstance(self.start_offset, int) or self.start_offset < 0:
            raise ValueError("start_offset must be a non-negative integer.")


@dataclass(frozen=True, slots=True)
class Continuation:
    """The server's own address for the next page.

    ``key`` identifies the page, so two continuations with equal keys lead to
    the same rows.
    """

    target: Any
    key: Hashable


@dataclass(frozen=True, slots=True)
class PagePosition:
    """One page to request, by offset or by the server's continuation."""

    offset: int
    record_count: int
    continuation: Continuation | None = None


@dataclass(frozen=True, slots=True)
class PageReading(Generic[PageT]):
    """A received page and what the server said about the rows after it.

    ``row_keys`` identifies the rows and is empty when any row has no identity.
    ``total`` counts every match from offset zero. ``more`` is the server's own
    statement that rows remain, or ``None`` when it made none.
    ``ends_if_repeated`` marks a page that linked to other pages but to none
    after it: it was the last if the next offset returns it again.
    ``offset_after_links`` allows an offset request to follow a linked page.
    ``keys_may_repeat`` says that rows are only known by their content, so that
    the next page may look the same. ``checkable_by_offset`` says that a request
    for one row past the ``total`` then tells whether the server sent the same
    page twice: only a server that ignores the offset returns a row.
    """

    page: PageT
    row_count: int
    row_keys: frozenset[Hashable] = frozenset()
    total: int | None = None
    more: bool | None = None
    continuation: Continuation | None = None
    ends_if_repeated: bool = False
    offset_after_links: bool = False
    keys_may_repeat: bool = False
    checkable_by_offset: bool = False


_REFUSED_PARAMETER_STATUSES = frozenset({400, 416, 422})


def refuses_offset(error: HonuaHttpError) -> bool:
    """Whether the server turned down the request for one row past the end, so that it does read the offset."""
    return error.status_code in _REFUSED_PARAMETER_STATUSES


def row_key_set(keys: Iterable[Hashable | None]) -> frozenset[Hashable]:
    """Return one key for each row, or an empty set when any row has none.

    Rows that share a key are numbered, so that a page never looks shorter
    than it is.
    """
    occurrences: Counter[Hashable] = Counter()
    numbered: set[Hashable] = set()
    for key in keys:
        if key is None:
            return frozenset()
        numbered.add((key, occurrences[key]))
        occurrences[key] += 1
    return frozenset(numbered)


class PageWalk(Generic[PageT]):
    """Track one paged read and raise when it cannot reach the last row."""

    def __init__(self, window: PageWindow) -> None:
        self._window = window
        self._rows_read = 0
        self._previous_row_keys: frozenset[Hashable] = frozenset()
        self._followed: set[Hashable] = set() if window.start_key is None else {window.start_key}
        self._ends_if_repeated = False
        self._offset_is_honoured = False
        #: A page that looks like the one before it, with its position, until a row past the end is asked for.
        self._held: tuple[PageReading[PageT], PagePosition] | None = None
        self._position = self._position_after()

    @property
    def position(self) -> PagePosition | None:
        """The next page to request, or ``None`` when the read is complete."""
        return self._position

    def accept(self, reading: PageReading[PageT]) -> PageReading[PageT] | None:
        """Check a page, and return the one to hand to the caller and pass to :meth:`advance`, if any."""
        if self._held is not None:
            if reading.row_count > 0:
                raise self._incomplete("the server returned the previous page again")
            return self._release()
        if self._repeats_previous_page(reading):
            if reading.keys_may_repeat and self._may_look_alike(reading):
                if reading.checkable_by_offset and reading.continuation is None and not self._offset_is_honoured:
                    self._held = (reading, self._requested())
                    self._position = PagePosition(reading.total or 0, 1)
                    return None
                return reading
            if self._ends_if_repeated and not reading.keys_may_repeat:
                self._position = None
                return None
            raise self._incomplete("the server returned the previous page again")
        self._previous_row_keys = reading.row_keys
        return reading

    def accept_refusal(self, error: HonuaHttpError) -> PageReading[PageT]:
        """Return the page that waited for the row past the end that the server refused, and raise any other *error*."""
        if self._held is None or not refuses_offset(error):
            raise error
        return self._release()

    def _release(self) -> PageReading[PageT]:
        if self._held is None:
            raise RuntimeError("No page waits for a check.")
        reading, self._position = self._held
        self._held = None
        self._offset_is_honoured = True
        return reading

    def advance(self, reading: PageReading[PageT]) -> None:
        """Move past an accepted page."""
        requested = self._requested()
        self._rows_read += reading.row_count
        if self._limit_reached() or not self._has_more(reading, requested):
            self._position = None
            return
        if reading.continuation is None:
            if reading.row_count == 0:
                raise self._incomplete("the server reported more rows but returned an empty page")
            if requested.continuation is not None and not reading.offset_after_links:
                raise self._incomplete("the server reported more rows but sent no link to them")
        elif reading.continuation.key in self._followed:
            raise self._incomplete("the server repeated a link to the next page")
        else:
            self._followed.add(reading.continuation.key)
        self._ends_if_repeated = reading.ends_if_repeated and reading.continuation is None and reading.total is None
        self._position = self._position_after(reading.continuation)

    def _requested(self) -> PagePosition:
        if self._position is None:
            raise RuntimeError("The page walk has already finished.")
        return self._position

    def _limit_reached(self) -> bool:
        return self._window.limit is not None and self._rows_read >= self._window.limit

    def _position_after(self, continuation: Continuation | None = None) -> PagePosition | None:
        if self._limit_reached():
            return None
        limit, page_size = self._window.limit, self._window.page_size
        record_count = page_size if limit is None else min(page_size, limit - self._rows_read)
        return PagePosition(self._next_offset(), record_count, continuation)

    def _next_offset(self) -> int:
        return self._window.start_offset + self._rows_read

    def _has_more(self, reading: PageReading[Any], requested: PagePosition) -> bool:
        if reading.continuation is not None or reading.more:
            return True
        if reading.total is not None:
            return self._next_offset() < reading.total
        if reading.more is None and requested.continuation is None:
            return reading.row_count >= requested.record_count
        return False

    def _repeats_previous_page(self, reading: PageReading[Any]) -> bool:
        # A shorter page may legitimately end on rows that edits moved across the page boundary.
        repeated_page_size = min(self._requested().record_count, len(self._previous_row_keys))
        return (
            bool(reading.row_keys)
            and reading.row_count >= repeated_page_size
            and reading.row_keys <= self._previous_row_keys
        )

    def _may_look_alike(self, reading: PageReading[Any]) -> bool:
        """Whether the server's count or its links account for a page of rows like the ones before it."""
        if reading.total is not None:
            return self._next_offset() + reading.row_count <= reading.total
        return reading.continuation is not None or self._requested().continuation is not None

    def _incomplete(self, reason: str) -> HonuaIncompleteResultError:
        return HonuaIncompleteResultError(reason, rows_read=self._rows_read, resume_offset=self._next_offset())


__all__ = [
    "Continuation",
    "PagePosition",
    "PageReading",
    "PageWalk",
    "PageWindow",
    "refuses_offset",
    "row_key_set",
]
