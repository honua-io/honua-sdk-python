"""loops that read every page and every row of a paged result."""
# AUTO-GENERATED from packages/honua-sdk/honua_sdk/_async_page_walker.py by scripts/gen_sync.py — do not edit by hand.
# Edit the async source-of-truth and run `python scripts/gen_sync.py`.

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping
from typing import TypeVar

import httpx

from ._client_protocol import SupportsSyncRequest
from ._json_pages import JsonObject, JsonPageSource
from ._page_walk import PagePosition, PageReading, PageWalk, PageWindow
from ._responses import parse_json_response_body
from .errors import HonuaHttpError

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
    walk: PageWalk[PageT] = PageWalk(window)
    while (position := walk.position) is not None:
        try:
            reading = fetch(position)
        except HonuaHttpError as error:
            accepted: PageReading[PageT] | None = walk.accept_refusal(error)
        else:
            accepted = walk.accept(reading)
        if accepted is not None:
            yield accepted.page
            walk.advance(accepted)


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


def walk_json_pages(
    client: SupportsSyncRequest,
    source: JsonPageSource,
    *,
    timeout: float | httpx.Timeout | None = None,
    extra_headers: Mapping[str, str] | None = None,
) -> Iterator[JsonObject]:
    """Yield the JSON pages of ``source``, following the server's links or stepping the offset."""

    parse_page = source.layout.parse_page or parse_json_response_body

    def request_page(position: PagePosition) -> PageReading[JsonObject]:
        request = source.request_at(position)
        if source.layout.send_as is not None:
            request = source.layout.send_as(request, str(client._base_url))
        response = client._request(
            request.method,
            request.url,
            params=request.params,
            json_body=request.json_body,
            timeout=timeout,
            extra_headers=extra_headers,
        )
        return source.read(parse_page(response), str(response.url))

    def fetch(position: PagePosition) -> PageReading[JsonObject]:
        try:
            return request_page(position)
        except HonuaHttpError as error:
            if not source.goes_on_without_total(error):
                raise
        return request_page(position)

    yield from walk_pages(fetch, source.window)


__all__ = ["walk_json_pages", "walk_pages", "walk_rows"]
