"""Page through columnar queries for ``iter_arrow`` and the table and frame readers."""

from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterator, Generator, Iterator, Mapping
from typing import TYPE_CHECKING, Any, Literal

from ._arrow_join import join_pages, join_statistics_pages
from ._async_page_walker import walk_pages_async
from ._endpoints import ColumnarQueryOptions
from ._geoservices_query import requests_statistics, statistics_order
from ._page_walk import PagePosition, PageReading, PageWindow, refuses_offset, row_key_set
from ._page_walker import walk_pages
from ._query import _coerce_total_count
from .errors import HonuaHttpError
from .models import ServiceAddress

if TYPE_CHECKING:
    import pyarrow as pa

ColumnarFormat = Literal["arrow", "parquet"]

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
        if requests_statistics(self._filters) and (order := statistics_order(self._filters)):
            self._filters["orderByFields"] = order
        self._request_options = {key: value for key, value in options.items() if key in _REQUEST_OPTION_KEYS}
        self._remaining = limit
        self._total: int | None = None
        self._row_count_requested = False
        self._row_keys: frozenset[Any] = frozenset()
        self._previous_rows: list[str] = []
        self._pages_told_apart = 0
        self._looks_repeated = False
        self._offset_honoured = False

    @property
    def _is_distinct(self) -> bool:
        return str(self._filters.get("returnDistinctValues", False)).casefold() == "true"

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
        that a page was cut short. It counts features, so it never describes
        statistics or distinct rows.
        """
        if self._row_count_requested or requests_statistics(self._filters) or self._is_distinct:
            return False
        return self.window.limit is None or table.num_rows < self.window.limit

    def record_row_count(self, payload: Mapping[str, Any]) -> None:
        self._row_count_requested = True
        self._total = _coerce_total_count(payload.get("count"))

    def identify(self, table: "pa.Table", position: PagePosition) -> None:
        """Work out what tells this page from the one before it: its object ids, or else its whole content."""
        self._row_keys = _object_ids(table)
        self._looks_repeated = False
        if self._row_keys or self._offset_honoured or table.num_rows == 0:
            return
        rows = [repr(row) for row in table.to_pylist()]
        repeated_page_size = min(position.record_count, len(self._previous_rows))
        if 0 < repeated_page_size <= len(rows) and rows == self._previous_rows[: len(rows)]:
            self._looks_repeated = True
        else:
            self._pages_told_apart += 1
            self._previous_rows = rows
        self._row_keys = frozenset({("page", self._pages_told_apart)})

    def offset_check_options(self, position: PagePosition) -> dict[str, Any] | None:
        """Options for a query past the last row, or ``None`` when this page needs no such check.

        Rows without object ids can be equal on two pages that the server read
        correctly. Only a server that ignores the offset returns rows past the
        last one.
        """
        if self._total is None or not self._looks_repeated:
            return None
        return self.page_options(PagePosition(self._total, position.record_count))

    def record_offset_check(self, past_the_end: "pa.Table") -> None:
        if past_the_end.num_rows == 0:
            self._trust_the_offset()

    def accept_refusal(self, error: HonuaHttpError) -> None:
        """Go on when the server refuses an offset as high as the match count, and raise any other *error*."""
        if not refuses_offset(error):
            raise error
        self._trust_the_offset()

    def _trust_the_offset(self) -> None:
        self._offset_honoured = True
        self._row_keys = frozenset()

    def read(self, table: "pa.Table") -> PageReading["pa.Table"]:
        return PageReading(
            page=table,
            row_count=table.num_rows,
            row_keys=self._row_keys,
            total=self._total,
            more=self._has_more(table) if self._total is None else None,
        )

    def _has_more(self, table: "pa.Table") -> bool:
        """Without a count, a read goes on until an empty page. Ungrouped statistics are one row in all."""
        is_ungrouped = requests_statistics(self._filters) and not self._filters.get("groupByFieldsForStatistics")
        return bool(table.num_rows > (1 if is_ungrouped else 0))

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


def _join(pages: list["pa.Table"], options: Mapping[str, Any] | None) -> "pa.Table":
    join = join_statistics_pages if requests_statistics((options or {}).get("extra_params")) else join_pages
    return join(pages)


class ArrowPager:
    """Read a layer's columnar pages with a synchronous client."""

    def __init__(
        self,
        client: Any,
        service_id: str | ServiceAddress,
        layer_id: int,
        response_format: ColumnarFormat = "arrow",
    ) -> None:
        self._client = client
        self._layer = (service_id, layer_id)
        self._query = client.query_parquet if response_format == "parquet" else client.query_arrow

    def iter_pages(
        self, *, where: str = "1=1", options: Mapping[str, Any] | None = None
    ) -> Generator["pa.Table", None]:
        """Yield each page that holds rows."""
        for table in self._walk(where, options or {}):
            if table.num_rows > 0:
                yield table

    def read_table(self, *, where: str = "1=1", options: Mapping[str, Any] | None = None) -> "pa.Table":
        """Return every row in one table, which has the layer's columns even when no row matches."""
        return _join(list(self._walk(where, options or {})), options)

    def _walk(self, where: str, options: Mapping[str, Any]) -> Iterator["pa.Table"]:
        from .arrow import ensure_pyarrow  # noqa: PLC0415

        ensure_pyarrow()
        read = _ArrowRead(options)

        def fetch(position: PagePosition) -> PageReading["pa.Table"]:
            table = self._query(*self._layer, where=where, **read.page_options(position))
            read.identify(table, position)
            if read.needs_row_count(table):
                payload = self._client.query_features(*self._layer, where=where, **read.row_count_options())
                read.record_row_count(payload)
            if (check := read.offset_check_options(position)) is not None:
                try:
                    read.record_offset_check(self._query(*self._layer, where=where, **check))
                except HonuaHttpError as error:
                    read.accept_refusal(error)
            return read.read(table)

        for page in walk_pages(fetch, read.window):
            yield read.clip(page)


class AsyncArrowPager:
    """Read a layer's columnar pages with an asynchronous client."""

    def __init__(
        self,
        client: Any,
        service_id: str | ServiceAddress,
        layer_id: int,
        response_format: ColumnarFormat = "arrow",
    ) -> None:
        self._client = client
        self._layer = (service_id, layer_id)
        self._query = client.query_parquet if response_format == "parquet" else client.query_arrow

    async def iter_pages(
        self, *, where: str = "1=1", options: Mapping[str, Any] | None = None
    ) -> AsyncGenerator["pa.Table", None]:
        """Yield each page that holds rows."""
        async for table in self._walk(where, options or {}):
            if table.num_rows > 0:
                yield table

    async def read_table(self, *, where: str = "1=1", options: Mapping[str, Any] | None = None) -> "pa.Table":
        """Return every row in one table, which has the layer's columns even when no row matches."""
        return _join([table async for table in self._walk(where, options or {})], options)

    async def _walk(self, where: str, options: Mapping[str, Any]) -> AsyncIterator["pa.Table"]:
        from .arrow import ensure_pyarrow  # noqa: PLC0415

        ensure_pyarrow()
        read = _ArrowRead(options)

        async def fetch(position: PagePosition) -> PageReading["pa.Table"]:
            table = await self._query(*self._layer, where=where, **read.page_options(position))
            read.identify(table, position)
            if read.needs_row_count(table):
                payload = await self._client.query_features(*self._layer, where=where, **read.row_count_options())
                read.record_row_count(payload)
            if (check := read.offset_check_options(position)) is not None:
                try:
                    read.record_offset_check(await self._query(*self._layer, where=where, **check))
                except HonuaHttpError as error:
                    read.accept_refusal(error)
            return read.read(table)

        async for page in walk_pages_async(fetch, read.window):
            yield read.clip(page)
