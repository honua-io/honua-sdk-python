"""Requests for, and readings of, the pages of a JSON list resource."""

from __future__ import annotations

import json
from collections.abc import Callable, Hashable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, urljoin, urlsplit, urlunsplit

import httpx

from ._masked_printing import print_without_credentials
from ._page_walk import Continuation, PagePosition, PageReading, PageWindow, row_key_set
from ._query import _coerce_total_count
from ._responses import required_rows
from .errors import HonuaHttpError

JsonObject = dict[str, Any]
QueryParams = dict[str, str | list[str]]

_DEFAULT_PAGE_SIZE = 100
_UNSUPPORTED_OPTION_STATUSES = frozenset({400, 403, 404, 405, 422, 501})
_NEXT_LINK_KEYS = ("@odata.nextLink", "nextLink", "next")


class RowContent(str):
    """The key of a row that is only known by its content, which other rows may share."""


@print_without_credentials
@dataclass(frozen=True, slots=True)
class PageLayout:
    """Where one protocol puts its rows, its match count and its paging parameters.

    ``ends_without_link`` says that a page with links but no next link is the
    last one. ``count_spans_links`` says that the requested row count covers a
    whole chain of next links, not one page. A chain that ends on another count
    was not bounded by it, so its last page is the last one. A page with fewer
    rows than requested that no link led to may be one that the server cut
    short, so only an empty page is the last one. ``parse_page`` is
    for a protocol whose responses say more about a page than their body does.
    ``send_as`` turns a request, given the base URL, into the one that is sent.
    ``total_params`` ask the server for the match count.
    """

    rows_of: Callable[[Mapping[str, Any]], list[JsonObject]]
    row_key: Callable[[JsonObject], Hashable | None]
    total_key: str = "numberMatched"
    count_param: str = "limit"
    offset_param: str = "offset"
    ends_without_link: bool = False
    count_spans_links: bool = False
    total_params: Mapping[str, str] = field(default_factory=dict)
    parse_page: Callable[[httpx.Response], JsonObject] | None = None
    send_as: Callable[[JsonPageRequest, str], JsonPageRequest] | None = None


@print_without_credentials
@dataclass(frozen=True, slots=True)
class JsonPageRequest:
    """One HTTP request for a page."""

    method: str
    url: str
    params: Mapping[str, Any] | None = None
    json_body: Mapping[str, Any] | None = None

    @property
    def key(self) -> Hashable:
        """Equal for two requests that lead to the same page."""
        content = json.dumps([self.params or {}, self.json_body], sort_keys=True, default=str)
        return (self.method, self.url, content)


def json_page_window(page_size: int | None, limit: int | None, offset: int | str | None = None) -> PageWindow:
    """Return the rows to read, with the default page size when the caller chose none."""
    return PageWindow(
        page_size=next((size for size in (page_size, limit) if size is not None and size > 0), _DEFAULT_PAGE_SIZE),
        limit=limit,
        start_offset=max(0, int(offset or 0)),
    )


def query_page_window(
    query: Mapping[str, Any] | None, arguments: tuple[int | None, int | None, int | None]
) -> PageWindow:
    """Return the rows to read for the page size, limit and offset in *arguments*.

    A ``limit`` or ``offset`` in the *query* itself is the page size or the first
    row, unless the arguments state another.
    """
    page_size, limit, offset = arguments
    stated = query or {}
    if page_size is None and stated.get("limit") is not None:
        page_size = int(stated["limit"])
    return json_page_window(page_size, limit, stated.get("offset") if offset is None else offset)


class JsonPageSource:
    """The pages of one read of a list resource.

    The filters and order come from ``first``, the rows to read from ``window``.
    """

    def __init__(self, layout: PageLayout, first: JsonPageRequest, window: PageWindow) -> None:
        self.layout = layout
        self._first = first
        self.window = window
        self._rows_requested = 0
        self._rows_received = 0
        self._rows_may_repeat = False
        self._total_was_sent = False
        self._total_is_refused = False
        self._offset_was_sent = True
        self._follows_link = False

    def request_at(self, position: PagePosition) -> JsonPageRequest:
        self._follows_link = position.continuation is not None
        if position.continuation is not None:
            request: JsonPageRequest = position.continuation.target
            self._offset_was_sent = self._offset_of(request) == str(position.offset)
            return request
        self._offset_was_sent = True
        self._rows_requested = position.record_count
        self._rows_received = 0
        window: dict[str, Any] = {
            self.layout.count_param: position.record_count,
            self.layout.offset_param: position.offset,
        }
        if self._asks_for_total():
            window.update(self.layout.total_params)
        if self._first.json_body is not None:
            return JsonPageRequest(
                self._first.method, self._first.url, self._first.params, {**self._first.json_body, **window}
            )
        return JsonPageRequest(self._first.method, self._first.url, {**(self._first.params or {}), **window})

    def _asks_for_total(self) -> bool:
        return self._rows_may_repeat and bool(self.layout.total_params) and not self._total_is_refused

    def goes_on_without_total(self, error: HonuaHttpError) -> bool:
        """Whether to repeat the request that failed with *error*, now without asking for the total.

        A server need not support that, and answers an unsupported option with a refusal.
        """
        if self._total_was_sent or not self._asks_for_total():
            return False
        self._total_is_refused = error.status_code in _UNSUPPORTED_OPTION_STATUSES
        return self._total_is_refused

    def read(self, page: JsonObject, response_url: str) -> PageReading[JsonObject]:
        rows = self.layout.rows_of(page)
        self._rows_received += len(rows)
        row_keys = [self._key_of(row) for row in rows]
        self._rows_may_repeat = self._rows_may_repeat or any(isinstance(key, RowContent) for key in row_keys)
        continuation = self._continuation(page, response_url)
        has_links = isinstance(page.get("links"), list)
        more: bool | None = None
        if self.layout.count_spans_links and self._rows_received <= self._rows_requested:
            is_cut_short = bool(rows) and not self._follows_link
            more = is_cut_short or self._rows_received == self._rows_requested
        elif has_links and self.layout.ends_without_link:
            more = False
        total = _coerce_total_count(page.get(self.layout.total_key))
        self._total_was_sent = self._total_was_sent or total is not None
        return PageReading(
            page=page,
            row_count=len(rows),
            row_keys=row_key_set(row_keys),
            total=total,
            more=more if total is None else None,
            continuation=continuation,
            ends_if_repeated=has_links,
            offset_after_links=self.layout.count_spans_links,
            keys_may_repeat=self._rows_may_repeat,
            checkable_by_offset=total is not None and self._offset_was_sent,
        )

    def _offset_of(self, request: JsonPageRequest) -> str:
        return str({**(request.params or {}), **(request.json_body or {})}.get(self.layout.offset_param))

    def _key_of(self, row: Any) -> Hashable:
        key = self.layout.row_key(row)
        return key if key is not None else RowContent(json.dumps(row, sort_keys=True, default=str))

    def _continuation(self, page: Mapping[str, Any], response_url: str) -> Continuation | None:
        link = next_link(page)
        if link is None:
            return None
        url, params = resolve_continuation_href(str(link["href"]), response_url)
        if str(link.get("method", "GET")).upper() == "POST":
            request = JsonPageRequest("POST", url, params or None, self._linked_body(link))
        else:
            request = JsonPageRequest("GET", url, params)
        return Continuation(request, request.key)

    def _linked_body(self, link: Mapping[str, Any]) -> dict[str, Any]:
        """The body of a link, laid over the caller's own body when the link says to merge them."""
        body = link.get("body")
        linked = dict(body) if isinstance(body, Mapping) else {}
        return {**self._first.json_body, **linked} if link.get("merge") and self._first.json_body else linked


def next_link(page: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """Return the link to the next page, whichever form the protocol gives it."""
    for key in _NEXT_LINK_KEYS:
        href = page.get(key)
        if isinstance(href, str) and href:
            return {"href": href}
    links = page.get("links")
    if not isinstance(links, Sequence) or isinstance(links, (str, bytes)):
        return None
    for link in links:
        if (
            isinstance(link, Mapping)
            and str(link.get("rel")).lower() == "next"
            and isinstance(link.get("href"), str)
            and link["href"].strip()
        ):
            return link
    return None


def resolve_continuation_href(href: str, response_url: str) -> tuple[str, QueryParams]:
    """Resolve a pagination ``href`` against the URL of the page that held it.

    Returns the absolute request URL (without query or fragment) and the query
    parameters, so the client can re-encode them consistently. A key that the
    link repeats keeps all of its values.
    """
    resolved = urlsplit(urljoin(response_url, href))
    params: QueryParams = {}
    for key, value in parse_qsl(resolved.query, keep_blank_values=True):
        known = params.get(key)
        if known is None:
            params[key] = value
        elif isinstance(known, list):
            known.append(value)
        else:
            params[key] = [known, value]
    return urlunsplit(resolved._replace(query="", fragment="")), params


def dict_rows(page: Mapping[str, Any], key: str) -> list[JsonObject]:
    """Return the objects listed under ``key``. A page without that list is not an empty page and raises."""
    return [row for row in required_rows(page, key) if isinstance(row, dict)]


__all__ = [
    "JsonObject",
    "JsonPageRequest",
    "JsonPageSource",
    "PageLayout",
    "RowContent",
    "dict_rows",
    "json_page_window",
    "next_link",
    "query_page_window",
    "resolve_continuation_href",
]
