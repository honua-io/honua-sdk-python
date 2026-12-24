"""Async loops that read every page and every row of a paged result."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Mapping
from typing import TypeVar

import httpx

from ._client_protocol import SupportsAsyncRequest
from ._json_pages import JsonObject, JsonPageSource
from ._page_walk import PagePosition, PageReading, PageWalk, PageWindow
from ._responses import parse_json_response_body
from .errors import HonuaHttpError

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
    walk: PageWalk[PageT] = PageWalk(window)
    while (position := walk.position) is not None:
        try:
            reading = await fetch(position)
        except HonuaHttpError as error:
            accepted: PageReading[PageT] | None = walk.accept_refusal(error)
        else:
            accepted = walk.accept(reading)
        if accepted is not None:
            yield accepted.page
            walk.advance(accepted)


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


async def walk_json_pages_async(
    client: SupportsAsyncRequest,
    source: JsonPageSource,
    *,
    timeout: float | httpx.Timeout | None = None,
    extra_headers: Mapping[str, str] | None = None,
) -> AsyncIterator[JsonObject]:
    """Yield the JSON pages of ``source``, following the server's links or stepping the offset."""

    parse_page = source.layout.parse_page or parse_json_response_body

    async def request_page(position: PagePosition) -> PageReading[JsonObject]:
        request = source.request_at(position)
        if source.layout.send_as is not None:
            request = source.layout.send_as(request, str(client._base_url))
        response = await client._request(
            request.method,
            request.url,
            params=request.params,
            json_body=request.json_body,
            timeout=timeout,
            extra_headers=extra_headers,
        )
        return source.read(parse_page(response), str(response.url))

    async def fetch(position: PagePosition) -> PageReading[JsonObject]:
        try:
            return await request_page(position)
        except HonuaHttpError as error:
            if not source.goes_on_without_total(error):
                raise
        return await request_page(position)

    async for page in walk_pages_async(fetch, source.window):
        yield page


__all__ = ["walk_json_pages_async", "walk_pages_async", "walk_rows_async"]
