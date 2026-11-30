"""Paginated GeoArrow table iterators backing ``iter_arrow`` and ``Source.iter_arrow``."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Mapping
from typing import TYPE_CHECKING, Any

from ._endpoints import ColumnarQueryOptions
from .models import ServiceAddress

if TYPE_CHECKING:
    import pyarrow as pa

_DEFAULT_ARROW_PAGE_SIZE = 1000
_DEFAULT_ARROW_MAX_PAGES = 100

_ARROW_PAGE_OPTION_KEYS = frozenset(
    {
        "out_fields",
        "return_geometry",
        "out_sr",
        "extra_params",
        "timeout",
        "extra_headers",
        "page_size",
        "max_pages",
        "limit",
        "offset",
    }
)


class ArrowPageOptions(ColumnarQueryOptions, total=False):
    """Optional keyword arguments accepted by ``iter_arrow(...)``."""

    page_size: int
    max_pages: int | None
    limit: int | None
    offset: int


def _prepare_arrow_paging(
    options: Mapping[str, Any],
) -> tuple[int, int | None, int | None, int, dict[str, Any]]:
    unexpected = sorted(set(options) - _ARROW_PAGE_OPTION_KEYS)
    if unexpected:
        raise TypeError(f"iter_arrow() got an unexpected keyword argument {unexpected[0]!r}")
    page_size = int(options.get("page_size", _DEFAULT_ARROW_PAGE_SIZE))
    max_pages = options.get("max_pages", _DEFAULT_ARROW_MAX_PAGES)
    limit = options.get("limit")
    base_extra = dict(options.get("extra_params") or {})
    raw_offset = options.get("offset")
    offset = int(raw_offset) if raw_offset is not None else int(base_extra.get("resultOffset", 0))
    if page_size <= 0:
        raise ValueError("page_size must be greater than zero.")
    if max_pages is not None and max_pages <= 0:
        raise ValueError("max_pages must be greater than zero.")
    if limit is not None and limit <= 0:
        raise ValueError("limit must be greater than zero.")
    if offset < 0:
        raise ValueError("offset must be non-negative.")

    base_opts = {
        key: value
        for key, value in options.items()
        if key in {"out_fields", "return_geometry", "out_sr", "timeout", "extra_headers"}
    }
    base_opts["extra_params"] = base_extra
    return page_size, max_pages, limit, offset, base_opts


def _build_page_options(
    base_opts: Mapping[str, Any],
    *,
    offset: int,
    record_count: int,
) -> dict[str, Any]:
    merged_extra = {
        **dict(base_opts.get("extra_params") or {}),
        "resultOffset": offset,
        "resultRecordCount": record_count,
    }
    return {**dict(base_opts), "extra_params": merged_extra}


def _advance_page_state(
    table: Any,
    state: tuple[int, int | None, int],
) -> tuple[Any | None, int, int | None, bool]:
    offset, remaining, record_count = state
    if table.num_rows == 0:
        return None, offset, remaining, True
    if remaining is not None and table.num_rows > remaining:
        table = table.slice(0, remaining)
    rows = int(table.num_rows)
    next_offset = offset + rows
    next_remaining = (remaining - rows) if remaining is not None else None
    done = rows < record_count or (next_remaining is not None and next_remaining <= 0)
    return table, next_offset, next_remaining, done


class ArrowPager:
    """Paginated synchronous GeoArrow table iterator backing ``HonuaClient.iter_arrow``."""

    def __init__(self, client: Any, service_id: str | ServiceAddress, layer_id: int) -> None:
        self._client = client
        self._service_id = service_id
        self._layer_id = layer_id

    def iter_pages(self, *, where: str = "1=1", options: Mapping[str, Any] | None = None) -> Iterator["pa.Table"]:
        from .arrow import ensure_pyarrow  # noqa: PLC0415
        from .protocols._base import _iter_page_indices  # noqa: PLC0415

        ensure_pyarrow()
        page_size, max_pages, remaining, offset, base_opts = _prepare_arrow_paging(options or {})
        for _ in _iter_page_indices(max_pages):
            record_count = page_size if remaining is None else min(page_size, remaining)
            page_opts = _build_page_options(base_opts, offset=offset, record_count=record_count)
            raw_table = self._client.query_arrow(self._service_id, self._layer_id, where=where, **page_opts)
            table, offset, remaining, done = _advance_page_state(raw_table, (offset, remaining, record_count))
            if table is not None:
                yield table
            if done:
                return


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
        from .protocols._base import _iter_page_indices  # noqa: PLC0415

        ensure_pyarrow()
        page_size, max_pages, remaining, offset, base_opts = _prepare_arrow_paging(options or {})
        for _ in _iter_page_indices(max_pages):
            record_count = page_size if remaining is None else min(page_size, remaining)
            page_opts = _build_page_options(base_opts, offset=offset, record_count=record_count)
            raw_table = await self._client.query_arrow(self._service_id, self._layer_id, where=where, **page_opts)
            table, offset, remaining, done = _advance_page_state(raw_table, (offset, remaining, record_count))
            if table is not None:
                yield table
            if done:
                return
