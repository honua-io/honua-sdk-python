"""Paginated GeoArrow table iterators backing ``iter_arrow`` and ``Source.iter_arrow``."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Mapping
from typing import TYPE_CHECKING, Any

from ._async_page_walker import walk_pages_async
from ._endpoints import ColumnarQueryOptions
from ._page_walk import PagePosition, PageReading, PageWindow, row_key_set
from ._page_walker import walk_pages
from ._query import _coerce_total_count
from .models import ServiceAddress

if TYPE_CHECKING:
    import pyarrow as pa

_DEFAULT_ARROW_PAGE_SIZE = 1000

_REQUEST_OPTION_KEYS = frozenset({"out_fields", "return_geometry", "out_sr", "timeout", "extra_headers"})
_ARROW_PAGE_OPTION_KEYS = _REQUEST_OPTION_KEYS | {"extra_params", "page_size", "limit", "offset"}
_PAGING_PARAMS = frozenset({"resultOffset", "resultRecordCount"})


class ArrowPageOptions(ColumnarQueryOptions, total=False):
    """Optional keyword arguments accepted by ``iter_arrow(...)``."""

    page_size: int
    limit: int | None
    offset: int


class _ArrowRead:
    """The requests, row count and row limit shared by every page of one read."""

    def __init__(self, options: Mapping[str, Any]) -> None:
        unexpected = sorted(set(options) - _ARROW_PAGE_OPTION_KEYS)
        if unexpected:
            raise TypeError(f"iter_arrow() got an unexpected keyword argument {unexpected[0]!r}")
        extra_params = dict(options.get("extra_params") or {})
        offset = options.get("offset")
        if offset is None:
            offset = extra_params.get("resultOffset", 0)
        limit = options.get("limit")
        if limit is not None and limit <= 0:
            raise ValueError("limit must be greater than zero.")
        if int(offset) < 0:
            raise ValueError("offset must be non-negative.")
        self.window = PageWindow(int(options.get("page_size", _DEFAULT_ARROW_PAGE_SIZE)), limit, int(offset))
        self._filters = {key: value for key, value in extra_params.items() if key not in _PAGING_PARAMS}
        self._request_options = {key: value for key, value in options.items() if key in _REQUEST_OPTION_KEYS}
        self._remaining = limit
        self._total: int | None = None
        self._row_count_requested = False

    @property
    def _is_statistics(self) -> bool:
        return "outStatistics" in self._filters

    def page_options(self, position: PagePosition) -> dict[str, Any]:
        window = {"resultOffset": position.offset, "resultRecordCount": position.record_count}
        return {**self._request_options, "extra_params": {**self._filters, **window}}

    def row_count_options(self) -> dict[str, Any]:
        """Options for a query that returns the number of matching rows."""
        filters = {key: value for key, value in self._filters.items() if key != "orderByFields"}
        options = {key: value for key, value in self._request_options.items() if key != "out_sr"}
        return {**options, "return_geometry": False, "extra_params": {**filters, "returnCountOnly": "true"}}

    def needs_row_count(self, table: "pa.Table") -> bool:
        """Whether this page leaves open where the last row is.

        An Arrow page carries no more-rows flag, so only the match count shows
        that a page was cut short. The count never describes statistics rows.
        """
        if self._row_count_requested or self._is_statistics or table.num_rows == 0:
            return False
        return self.window.limit is None or table.num_rows < self.window.limit

    def record_row_count(self, payload: Mapping[str, Any]) -> None:
        self._row_count_requested = True
        self._total = _coerce_total_count(payload.get("count"))

    def read(self, table: "pa.Table") -> PageReading["pa.Table"]:
        reads_until_empty = self._total is None and not self._is_statistics
        return PageReading(
            page=table,
            row_count=table.num_rows,
            row_keys=_object_ids(table),
            total=self._total,
            more=table.num_rows > 0 if reads_until_empty else None,
        )

    def clip(self, table: "pa.Table") -> "pa.Table":
        """Drop rows past the limit, which a server may ignore."""
        if self._remaining is None:
            return table
        if table.num_rows > self._remaining:
            table = table.slice(0, self._remaining)
        self._remaining -= table.num_rows
        return table


def _object_ids(table: "pa.Table") -> frozenset[Any]:
    names = [name for name in getattr(table, "column_names", ()) if name.casefold() == "objectid"]
    return row_key_set(table.column(names[0]).to_pylist()) if len(names) == 1 else frozenset()


class ArrowPager:
    """Paginated synchronous GeoArrow table iterator backing ``HonuaClient.iter_arrow``."""

    def __init__(self, client: Any, service_id: str | ServiceAddress, layer_id: int) -> None:
        self._client = client
        self._service_id = service_id
        self._layer_id = layer_id

    def iter_pages(self, *, where: str = "1=1", options: Mapping[str, Any] | None = None) -> Iterator["pa.Table"]:
        from .arrow import ensure_pyarrow  # noqa: PLC0415

        ensure_pyarrow()
        read = _ArrowRead(options or {})
        layer = (self._service_id, self._layer_id)

        def fetch(position: PagePosition) -> PageReading["pa.Table"]:
            table = self._client.query_arrow(*layer, where=where, **read.page_options(position))
            if read.needs_row_count(table):
                read.record_row_count(self._client.query_features(*layer, where=where, **read.row_count_options()))
            return read.read(table)

        for page in walk_pages(fetch, read.window):
            table = read.clip(page)
            if table.num_rows > 0:
                yield table


class AsyncArrowPager:
    """Paginated asynchronous GeoArrow table iterator backing ``AsyncHonuaClient.iter_arrow``."""

    def __init__(self, client: Any, service_id: str | ServiceAddress, layer_id: int) -> None:
        self._client = client
        self._service_id = service_id
        self._layer_id = layer_id

    async def iter_pages(
        self, *, where: str = "1=1", options: Mapping[str, Any] | None = None
    ) -> AsyncIterator["pa.Table"]:
        from .arrow import ensure_pyarrow  # noqa: PLC0415

        ensure_pyarrow()
        read = _ArrowRead(options or {})
        layer = (self._service_id, self._layer_id)

        async def fetch(position: PagePosition) -> PageReading["pa.Table"]:
            table = await self._client.query_arrow(*layer, where=where, **read.page_options(position))
            if read.needs_row_count(table):
                payload = await self._client.query_features(*layer, where=where, **read.row_count_options())
                read.record_row_count(payload)
            return read.read(table)

        async for page in walk_pages_async(fetch, read.window):
            table = read.clip(page)
            if table.num_rows > 0:
                yield table
