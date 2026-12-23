"""Typed sync and async sub-clients for Honua Admin scheduled exports."""

from __future__ import annotations

from typing import Unpack

from honua_sdk.http import decode_model, encode_path_segment, with_rows

from ._schedules_models import (
    ScheduledExport,
    ScheduledExportPage,
    ScheduledExportQuery,
    ScheduledExportRequest,
    ScheduledExportRun,
    ScheduledExportRunPage,
    ScheduledExportRunsQuery,
    ShareExportDestinationType,
    ShareExportRunStatus,
    ShareExportScheduleState,
)
from ._subclient_options import AdminCallOptions, AdminWriteOptions
from ._transport import SupportsAsyncAdminTransport, SupportsSyncAdminTransport

_SHARE_EXPORTS_BASE = "/api/v1/admin/share/exports"


def _require_id(value: str, label: str) -> str:
    trimmed = value.strip()
    if not trimmed:
        raise ValueError(f"{label} must not be empty.")
    return encode_path_segment(trimmed)


# gen_sync: begin SchedulesClient from AsyncSchedulesClient
# AUTO-GENERATED from AsyncSchedulesClient by scripts/gen_sync.py — do not edit by hand.
class SchedulesClient:
    """Synchronous admin sub-client for scheduled Share exports and run history."""

    def __init__(self, client: SupportsSyncAdminTransport) -> None:
        self._client = client

    def list(
        self,
        query: ScheduledExportQuery | None = None,
        **options: Unpack[AdminCallOptions],
    ) -> ScheduledExportPage:
        """List scheduled Share export definitions."""
        params = query.to_params() if query is not None else None
        payload = self._client._request_json("GET", _SHARE_EXPORTS_BASE, params=params, **options)
        return decode_model(ScheduledExportPage.from_dict, with_rows(payload, "items"))

    def get(self, export_id: str, **options: Unpack[AdminCallOptions]) -> ScheduledExport:
        """Fetch a single scheduled export definition by ID."""
        segment = _require_id(export_id, "export_id")
        payload = self._client._request_json("GET", f"{_SHARE_EXPORTS_BASE}/{segment}", **options)
        return decode_model(ScheduledExport.from_dict, payload)

    def create(self, request: ScheduledExportRequest, **options: Unpack[AdminWriteOptions]) -> ScheduledExport:
        """Create a new scheduled export definition."""
        payload = self._client._request_json("POST", _SHARE_EXPORTS_BASE, json_body=request.to_dict(), **options)
        return decode_model(ScheduledExport.from_dict, payload)

    def update(
        self,
        export_id: str,
        request: ScheduledExportRequest,
        **options: Unpack[AdminWriteOptions],
    ) -> ScheduledExport:
        """Replace an existing scheduled export definition."""
        segment = _require_id(export_id, "export_id")
        payload = self._client._request_json(
            "PUT", f"{_SHARE_EXPORTS_BASE}/{segment}", json_body=request.to_dict(), **options
        )
        return decode_model(ScheduledExport.from_dict, payload)

    def delete(self, export_id: str, **options: Unpack[AdminWriteOptions]) -> None:
        """Delete a scheduled export definition and its run history."""
        segment = _require_id(export_id, "export_id")
        self._client._request_json("DELETE", f"{_SHARE_EXPORTS_BASE}/{segment}", **options)

    def trigger(self, export_id: str, **options: Unpack[AdminWriteOptions]) -> ScheduledExportRun:
        """Manually trigger an immediate run for *export_id*."""
        segment = _require_id(export_id, "export_id")
        payload = self._client._request_json("POST", f"{_SHARE_EXPORTS_BASE}/{segment}/trigger", **options)
        return decode_model(ScheduledExportRun.from_dict, payload)

    def pause(self, export_id: str, **options: Unpack[AdminWriteOptions]) -> ScheduledExport:
        """Pause recurring execution of *export_id*."""
        segment = _require_id(export_id, "export_id")
        payload = self._client._request_json("POST", f"{_SHARE_EXPORTS_BASE}/{segment}/pause", **options)
        return decode_model(ScheduledExport.from_dict, payload)

    def resume(self, export_id: str, **options: Unpack[AdminWriteOptions]) -> ScheduledExport:
        """Resume recurring execution of *export_id*."""
        segment = _require_id(export_id, "export_id")
        payload = self._client._request_json("POST", f"{_SHARE_EXPORTS_BASE}/{segment}/resume", **options)
        return decode_model(ScheduledExport.from_dict, payload)

    def list_runs(
        self,
        export_id: str,
        query: ScheduledExportRunsQuery | None = None,
        **options: Unpack[AdminCallOptions],
    ) -> ScheduledExportRunPage:
        """List execution history for *export_id*."""
        segment = _require_id(export_id, "export_id")
        params = query.to_params() if query is not None else None
        payload = self._client._request_json(
            "GET", f"{_SHARE_EXPORTS_BASE}/{segment}/runs", params=params, **options
        )
        return decode_model(ScheduledExportRunPage.from_dict, with_rows(payload, "items"))

    def get_run(self, export_id: str, run_id: str, **options: Unpack[AdminCallOptions]) -> ScheduledExportRun:
        """Fetch detail for a single execution run of *export_id*."""
        export_seg = _require_id(export_id, "export_id")
        run_seg = _require_id(run_id, "run_id")
        payload = self._client._request_json(
            "GET", f"{_SHARE_EXPORTS_BASE}/{export_seg}/runs/{run_seg}", **options
        )
        return decode_model(ScheduledExportRun.from_dict, payload)
# gen_sync: end SchedulesClient


class AsyncSchedulesClient:
    """Asynchronous admin sub-client for scheduled Share exports and run history."""

    def __init__(self, client: SupportsAsyncAdminTransport) -> None:
        self._client = client

    async def list(
        self,
        query: ScheduledExportQuery | None = None,
        **options: Unpack[AdminCallOptions],
    ) -> ScheduledExportPage:
        """List scheduled Share export definitions."""
        params = query.to_params() if query is not None else None
        payload = await self._client._request_json("GET", _SHARE_EXPORTS_BASE, params=params, **options)
        return decode_model(ScheduledExportPage.from_dict, with_rows(payload, "items"))

    async def get(self, export_id: str, **options: Unpack[AdminCallOptions]) -> ScheduledExport:
        """Fetch a single scheduled export definition by ID."""
        segment = _require_id(export_id, "export_id")
        payload = await self._client._request_json("GET", f"{_SHARE_EXPORTS_BASE}/{segment}", **options)
        return decode_model(ScheduledExport.from_dict, payload)

    async def create(self, request: ScheduledExportRequest, **options: Unpack[AdminWriteOptions]) -> ScheduledExport:
        """Create a new scheduled export definition."""
        payload = await self._client._request_json("POST", _SHARE_EXPORTS_BASE, json_body=request.to_dict(), **options)
        return decode_model(ScheduledExport.from_dict, payload)

    async def update(
        self,
        export_id: str,
        request: ScheduledExportRequest,
        **options: Unpack[AdminWriteOptions],
    ) -> ScheduledExport:
        """Replace an existing scheduled export definition."""
        segment = _require_id(export_id, "export_id")
        payload = await self._client._request_json(
            "PUT", f"{_SHARE_EXPORTS_BASE}/{segment}", json_body=request.to_dict(), **options
        )
        return decode_model(ScheduledExport.from_dict, payload)

    async def delete(self, export_id: str, **options: Unpack[AdminWriteOptions]) -> None:
        """Delete a scheduled export definition and its run history."""
        segment = _require_id(export_id, "export_id")
        await self._client._request_json("DELETE", f"{_SHARE_EXPORTS_BASE}/{segment}", **options)

    async def trigger(self, export_id: str, **options: Unpack[AdminWriteOptions]) -> ScheduledExportRun:
        """Manually trigger an immediate run for *export_id*."""
        segment = _require_id(export_id, "export_id")
        payload = await self._client._request_json("POST", f"{_SHARE_EXPORTS_BASE}/{segment}/trigger", **options)
        return decode_model(ScheduledExportRun.from_dict, payload)

    async def pause(self, export_id: str, **options: Unpack[AdminWriteOptions]) -> ScheduledExport:
        """Pause recurring execution of *export_id*."""
        segment = _require_id(export_id, "export_id")
        payload = await self._client._request_json("POST", f"{_SHARE_EXPORTS_BASE}/{segment}/pause", **options)
        return decode_model(ScheduledExport.from_dict, payload)

    async def resume(self, export_id: str, **options: Unpack[AdminWriteOptions]) -> ScheduledExport:
        """Resume recurring execution of *export_id*."""
        segment = _require_id(export_id, "export_id")
        payload = await self._client._request_json("POST", f"{_SHARE_EXPORTS_BASE}/{segment}/resume", **options)
        return decode_model(ScheduledExport.from_dict, payload)

    async def list_runs(
        self,
        export_id: str,
        query: ScheduledExportRunsQuery | None = None,
        **options: Unpack[AdminCallOptions],
    ) -> ScheduledExportRunPage:
        """List execution history for *export_id*."""
        segment = _require_id(export_id, "export_id")
        params = query.to_params() if query is not None else None
        payload = await self._client._request_json(
            "GET", f"{_SHARE_EXPORTS_BASE}/{segment}/runs", params=params, **options
        )
        return decode_model(ScheduledExportRunPage.from_dict, with_rows(payload, "items"))

    async def get_run(self, export_id: str, run_id: str, **options: Unpack[AdminCallOptions]) -> ScheduledExportRun:
        """Fetch detail for a single execution run of *export_id*."""
        export_seg = _require_id(export_id, "export_id")
        run_seg = _require_id(run_id, "run_id")
        payload = await self._client._request_json(
            "GET", f"{_SHARE_EXPORTS_BASE}/{export_seg}/runs/{run_seg}", **options
        )
        return decode_model(ScheduledExportRun.from_dict, payload)


__all__ = [
    "AsyncSchedulesClient",
    "ScheduledExport",
    "ScheduledExportPage",
    "ScheduledExportQuery",
    "ScheduledExportRequest",
    "ScheduledExportRun",
    "ScheduledExportRunPage",
    "ScheduledExportRunsQuery",
    "SchedulesClient",
    "ShareExportDestinationType",
    "ShareExportRunStatus",
    "ShareExportScheduleState",
]
