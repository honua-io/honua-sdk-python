"""Async loops that read every page and every row of a paged result."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from typing import TypeVar

from ._page_walk import PagePosition, PageReading, PageWalk, PageWindow

PageT = TypeVar("PageT")
RowT = TypeVar("RowT")


async def walk_pages_async(
    fetch: Callable[[PagePosition], Awaitable[PageReading[PageT]]],
    window: PageWindow,
) -> AsyncIterator[PageT]:
    """Yield pages until the last row is read.

    Raises:
        HonuaIncompleteResultError: The server stopped advancing before the
            last row.
    """
    walk = PageWalk(window)
    while (position := walk.position) is not None:
        reading = await fetch(position)
        walk.accept(reading)
        yield reading.page
        walk.advance(reading)


async def walk_rows_async(
    pages: AsyncIterator[PageT],
    rows_of: Callable[[PageT], Iterable[RowT]],
    limit: int | None = None,
) -> AsyncIterator[RowT]:
    """Yield the rows of each page, dropping any that a page holds past ``limit``."""
    emitted = 0
    async for page in pages:
        for row in rows_of(page):
            if limit is not None and emitted >= limit:
                return
            yield row
            emitted += 1


__all__ = ["walk_pages_async", "walk_rows_async"]
