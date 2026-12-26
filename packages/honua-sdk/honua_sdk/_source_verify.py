"""Helpers for verified layer reads (``verify=True``), ``pages()``, and CLI bbox parsing."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from dataclasses import replace
from typing import Any

from ._bbox import FLAT_RULE, format_bbox
from ._source_statistics import extract_count
from .models import Pagination, Query, QueryFeature, ReadVerification, Result

_DEFAULT_PAGE_SIZE = 1000


def call_opts(timeout: Any, extra_headers: Any, idempotency_key: Any) -> dict[str, Any]:
    """Pack per-call transport overrides for verified queries and page reads."""
    return {"timeout": timeout, "extra_headers": extra_headers, "idempotency_key": idempotency_key}


def normalize_bbox_argv(argv: Sequence[str]) -> list[str]:
    """Fold ``--bbox -122,...`` into ``--bbox=-122,...`` so argparse accepts negative longitudes."""
    out: list[str] = []
    idx = 0
    while idx < len(argv):
        arg = argv[idx]
        if arg == "--bbox" and idx + 1 < len(argv) and argv[idx + 1].startswith("-"):
            out.append(f"--bbox={argv[idx + 1]}")
            idx += 2
            continue
        out.append(arg)
        idx += 1
    return out


def _prepare_verified_read(source: Any, query_model: Query) -> tuple[Query, Query]:
    if query_model.limit is not None or query_model.offset:
        raise ValueError("verify=True cannot be combined with limit or offset.")
    count_agg = {**(query_model.aggregation or {}), "return_count_only": True}
    count_query = replace(query_model, order_by=None, pagination=Pagination(), aggregation=count_agg)
    id_field = source.descriptor.raw.get("objectIdField")
    ordered = ordered_verification_query(query_model, id_field if isinstance(id_field, str) else None)
    return count_query, ordered


def run_verified_query_sync(
    source: Any,
    query_model: Query,
    opts: Mapping[str, Any],
) -> Result[QueryFeature]:
    """Count before and after an ordered sync read and attach :class:`ReadVerification`."""
    count_query, ordered = _prepare_verified_read(source, query_model)
    before = extract_count(source.id, source.query(count_query, **opts))
    result = source.query(ordered, **opts)
    after = extract_count(source.id, source.query(count_query, **opts))
    return build_verified_result(before, after, result)


async def run_verified_query_async(
    source: Any,
    query_model: Query,
    opts: Mapping[str, Any],
) -> Result[QueryFeature]:
    """Count before and after an ordered async read and attach :class:`ReadVerification`."""
    count_query, ordered = _prepare_verified_read(source, query_model)
    before = extract_count(source.id, await source.query(count_query, **opts))
    result = await source.query(ordered, **opts)
    after = extract_count(source.id, await source.query(count_query, **opts))
    return build_verified_result(before, after, result)


def _page_size_for(query_model: Query) -> int:
    size = query_model.page_size if query_model.page_size is not None else _DEFAULT_PAGE_SIZE
    if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
        raise ValueError(f"page_size must be a positive integer; got {size!r}.")
    return size


def _page_result(source: Any, query_model: Query, features: list[QueryFeature]) -> Result[QueryFeature]:
    return Result(
        features=tuple(features),
        protocol=source.descriptor.protocol,
        source_id=source.descriptor.id,
        query=query_model,
    )


def iter_pages_sync(
    source: Any,
    query_model: Query,
    opts: Mapping[str, Any],
) -> Iterator[Result[QueryFeature]]:
    """Yield page-sized sync :class:`Result` batches from ``source.stream(...)``."""
    page_size = _page_size_for(query_model)
    batch: list[QueryFeature] = []
    for feature in source.stream(query_model, **opts):
        batch.append(feature)
        if len(batch) >= page_size:
            yield _page_result(source, query_model, batch)
            batch = []
    if batch:
        yield _page_result(source, query_model, batch)


async def iter_pages_async(
    source: Any,
    query_model: Query,
    opts: Mapping[str, Any],
) -> AsyncIterator[Result[QueryFeature]]:
    """Yield page-sized async :class:`Result` batches from ``source.stream(...)``."""
    page_size = _page_size_for(query_model)
    batch: list[QueryFeature] = []
    async for feature in source.stream(query_model, **opts):
        batch.append(feature)
        if len(batch) >= page_size:
            yield _page_result(source, query_model, batch)
            batch = []
    if batch:
        yield _page_result(source, query_model, batch)


def ordered_verification_query(query: Query, id_field: str | None) -> Query:
    """Ensure a deterministic ``order_by`` when walking rows for a verified read."""
    if query.order_by or not id_field:
        return query
    return replace(query, order_by=(f"{id_field} ASC",))


def build_verified_result(
    expected_before: int,
    expected_after: int,
    result: Result[QueryFeature],
) -> Result[QueryFeature]:
    """Attach a :class:`ReadVerification` record checking counts and duplicate IDs."""
    seen: set[object] = set()
    duplicates = 0
    for feature in result.features:
        key = feature.id
        if key is None:
            continue
        if key in seen:
            duplicates += 1
        else:
            seen.add(key)
    received = len(result.features)
    changed = expected_after != expected_before or received != expected_before
    verification = ReadVerification(
        expected=expected_before,
        received=received,
        duplicates=duplicates,
        changed_during_read=changed,
        complete=not changed and duplicates == 0,
    )
    return replace(result, verification=verification)


def parse_bbox_arg(raw_bbox: str) -> str:
    """Validate and format a ``MINX,MINY,MAXX,MAXY`` CLI bbox string."""
    return format_bbox(raw_bbox, FLAT_RULE)
