"""Sync and async HTTP readers for ``honua.job-diagnostics/v1``."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from typing import cast

from honua_sdk._async_page_walker import walk_pages_async
from honua_sdk._client_protocol import SupportsAsyncRequest, SupportsSyncRequest
from honua_sdk._http import encode_path_segment
from honua_sdk._page_walk import Continuation, PagePosition, PageReading, PageWindow
from honua_sdk._page_walker import walk_pages

from ._coerce import DEFAULT_EVENT_LIMIT, JsonObject, _validate_events
from ._models import JobDiagnostics, parse_job_diagnostics


class GpDiagnostics:
    """Synchronous reader for the canonical job diagnostics projection."""

    def __init__(self, client: SupportsSyncRequest) -> None:
        self._client = client

    def diagnostics(
        self,
        job_id: str,
        *,
        events: int = DEFAULT_EVENT_LIMIT,
        event_cursor: str | None = None,
    ) -> JobDiagnostics:
        """Return one bounded diagnostics page for ``job_id``.

        Omit ``event_cursor`` for the recent tail. Pass ``events.first_cursor``
        (``start``) or ``events.next_cursor`` to read another bounded page.
        The returned page keeps cursors, truncation, and evidence markers.
        """
        document = self._client._request_json(
            "GET",
            _diagnostics_path(job_id),
            params=_diagnostics_params(events, event_cursor),
        )
        return parse_job_diagnostics(document)

    def iter_event_pages(
        self,
        job_id: str,
        *,
        events: int = DEFAULT_EVENT_LIMIT,
        event_cursor: str | None = "start",
    ) -> Iterator[JobDiagnostics]:
        """Yield bounded event pages in append order until ``nextCursor`` ends."""

        def fetch(position: PagePosition) -> PageReading[JobDiagnostics]:
            cursor = _cursor_at(position, event_cursor)
            return _event_page_reading(self.diagnostics(job_id, events=events, event_cursor=cursor))

        yield from walk_pages(fetch, _event_window(events, event_cursor))


class AsyncGpDiagnostics:
    """Asynchronous reader for the canonical job diagnostics projection."""

    def __init__(self, client: SupportsAsyncRequest) -> None:
        self._client = client

    async def diagnostics(
        self,
        job_id: str,
        *,
        events: int = DEFAULT_EVENT_LIMIT,
        event_cursor: str | None = None,
    ) -> JobDiagnostics:
        """Return one bounded diagnostics page for ``job_id``."""
        document = await self._client._request_json(
            "GET",
            _diagnostics_path(job_id),
            params=_diagnostics_params(events, event_cursor),
        )
        return parse_job_diagnostics(document)

    async def iter_event_pages(
        self,
        job_id: str,
        *,
        events: int = DEFAULT_EVENT_LIMIT,
        event_cursor: str | None = "start",
    ) -> AsyncIterator[JobDiagnostics]:
        """Yield bounded event pages in append order until ``nextCursor`` ends."""

        async def fetch(position: PagePosition) -> PageReading[JobDiagnostics]:
            cursor = _cursor_at(position, event_cursor)
            return _event_page_reading(await self.diagnostics(job_id, events=events, event_cursor=cursor))

        async for page in walk_pages_async(fetch, _event_window(events, event_cursor)):
            yield page


def _diagnostics_path(job_id: str) -> str:
    if not isinstance(job_id, str) or not job_id.strip():
        raise ValueError("job_id is required")
    return f"/api/v1/admin/jobs/{encode_path_segment(job_id)}/diagnostics"


def _diagnostics_params(events: int, event_cursor: str | None) -> JsonObject:
    params: JsonObject = {"events": _validate_events(events)}
    if event_cursor is not None:
        if not isinstance(event_cursor, str) or not event_cursor:
            raise ValueError("event_cursor must be a non-empty string")
        params["eventCursor"] = event_cursor
    return params


def _event_window(events: int, event_cursor: str | None) -> PageWindow:
    return PageWindow(_validate_events(events), start_key=event_cursor)


def _cursor_at(position: PagePosition, event_cursor: str | None) -> str | None:
    if position.continuation is None:
        return event_cursor
    return cast(str, position.continuation.target)


def _event_page_reading(page: JobDiagnostics) -> PageReading[JobDiagnostics]:
    cursor = page.events.next_cursor
    return PageReading(
        page=page,
        row_count=len(page.events.items),
        more=False,
        continuation=None if cursor is None else Continuation(cursor, cursor),
    )
