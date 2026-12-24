"""Read a long id selection in requests that each name few enough ids for the server."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from itertools import chain

from ._source_query import _aggregation_fields
from .models import Query, QueryFeature, Result

_IDS_PER_REQUEST = 250
_ID_SPLITTING_PROTOCOLS = frozenset(("grpc", "odata"))
#: Raw OData options that cover the whole selection, like an order or an offset.
_WHOLE_SELECTION_OPTIONS = frozenset(("$apply", "$orderby", "$skip", "$top"))


class SelectionBatches:
    """The queries that together read *query*, and the one result of their answers.

    An order, an offset or statistics cover the whole selection, so such a query stays in one piece
    and the server decides whether it accepts the number of ids.
    """

    def __init__(self, query: Query, protocol: str) -> None:
        self._query = query
        self._is_split = protocol in _ID_SPLITTING_PROTOCOLS and _can_be_split(query)
        *_, counts_only = _aggregation_fields(query)
        self._remaining = None if counts_only else query.limit
        self._results: list[Result[QueryFeature]] = []
        self._stopped_early = False

    def __iter__(self) -> Iterator[Query]:
        if self._remaining == 0 or not self._is_split:
            yield self._query
            return
        ids = sorted(set(self._query.ids or ()))
        for start in range(0, len(ids), _IDS_PER_REQUEST):
            if start and self._remaining == 0:
                self._stopped_early = True
                return
            yield replace(
                self._query,
                ids=ids[start : start + _IDS_PER_REQUEST],
                pagination=replace(self._query.pagination, limit=self._remaining),
            )

    def count_rows(self, row_count: int) -> None:
        if self._remaining is not None:
            self._remaining -= row_count

    def add(self, result: Result[QueryFeature]) -> None:
        self._results.append(result)
        if self._remaining is not None:
            self._remaining = max(0, self._remaining - len(result.features))

    def result(self) -> Result[QueryFeature]:
        first, *others = self._results
        if not others and not self._stopped_early:
            return replace(first, query=self._query)
        totals = [result.total_count for result in self._results if result.total_count is not None]
        return replace(
            first,
            features=tuple(chain.from_iterable(result.features for result in self._results)),
            total_count=sum(totals) if len(totals) == len(self._results) and not self._stopped_early else None,
            exceeded_transfer_limit=self._stopped_early or any(part.exceeded_transfer_limit for part in self._results),
            extent=None,
            raw=next((result.raw for result in self._results if result.raw), first.raw),
            raw_legacy=None,
            query=self._query,
        )


def _can_be_split(query: Query) -> bool:
    if query.ids is None or len(query.ids) <= _IDS_PER_REQUEST or query.order_by or query.offset:
        return False
    if not _WHOLE_SELECTION_OPTIONS.isdisjoint(query.extra_params):
        return False
    out_statistics, _, return_distinct, _ = _aggregation_fields(query)
    return not (out_statistics or return_distinct)
