"""loops that read every page and every row of a paged result."""
# AUTO-GENERATED from packages/honua-sdk/honua_sdk/_async_page_walker.py by scripts/gen_sync.py — do not edit by hand.
# Edit the async source-of-truth and run `python scripts/gen_sync.py`.

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from typing import TypeVar

from ._page_walk import PagePosition, PageReading, PageWalk, PageWindow

PageT = TypeVar("PageT")
RowT = TypeVar("RowT")


def walk_pages(
    fetch: Callable[[PagePosition], PageReading[PageT]],
    window: PageWindow,
) -> Iterator[PageT]:
    """Yield pages until the last row is read.

    Raises:
        HonuaIncompleteResultError: The server stopped advancing before the
            last row.
    """
    walk = PageWalk(window)
    while (position := walk.position) is not None:
        reading = fetch(position)
        walk.accept(reading)
        yield reading.page
        walk.advance(reading)


def walk_rows(
    pages: Iterator[PageT],
    rows_of: Callable[[PageT], Iterable[RowT]],
    limit: int | None = None,
) -> Iterator[RowT]:
    """Yield the rows of each page, dropping any that a page holds past ``limit``."""
    emitted = 0
    for page in pages:
        for row in rows_of(page):
            if limit is not None and emitted >= limit:
                return
            yield row
            emitted += 1


__all__ = ["walk_pages", "walk_rows"]
