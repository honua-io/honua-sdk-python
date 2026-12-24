"""Control-plane job diagnostics client reading ``GET /api/v1/admin/jobs/{jobId}/diagnostics``."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, cast

import httpx
from honua_sdk._json_parse_errors import JSON_PARSE_ERRORS
from honua_sdk.gp_diagnostics import (
    DEFAULT_EVENT_LIMIT,
    MAX_EVENT_LIMIT,
    SCHEMA_ID,
    AsyncGpDiagnostics,
    GpDiagnostics,
    GpDiagnosticsContractError,
    JobDiagnostics,
    format_job_diagnostics,
    parse_job_diagnostics,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from honua_sdk._client_protocol import SupportsAsyncRequest, SupportsSyncRequest

    from ._async_client import AsyncHonuaAdminClient
    from ._client import HonuaAdminClient

__all__ = [
    "DEFAULT_EVENT_LIMIT",
    "MAX_EVENT_LIMIT",
    "SCHEMA_ID",
    "AdminJobDiagnostics",
    "AsyncAdminJobDiagnostics",
    "JobDiagnostics",
    "format_job_diagnostics",
    "parse_job_diagnostics",
]


def _decode_diagnostics_object(response: httpx.Response) -> dict[str, Any]:
    if not response.content:
        raise GpDiagnosticsContractError("job diagnostics document must be an object")
    try:
        payload = response.json()
    except JSON_PARSE_ERRORS as exc:
        raise GpDiagnosticsContractError("job diagnostics document must be valid JSON") from exc
    if not isinstance(payload, dict):
        raise GpDiagnosticsContractError("job diagnostics document must be an object")
    return payload


class _SyncAdminDiagnosticsTransport:
    """Thin adapter forwarding raw-JSON diagnostics GETs through :class:`HonuaAdminClient`."""

    def __init__(self, admin: "HonuaAdminClient") -> None:
        self._admin = admin

    def _request_json(self, method: str, path: str, *, params: Mapping[str, Any] | None = None) -> dict[str, Any]:
        return _decode_diagnostics_object(self._admin._request(method, path, params=params))


class _AsyncAdminDiagnosticsTransport:
    """Thin adapter forwarding raw-JSON diagnostics GETs through :class:`AsyncHonuaAdminClient`."""

    def __init__(self, admin: "AsyncHonuaAdminClient") -> None:
        self._admin = admin

    async def _request_json(
        self, method: str, path: str, *, params: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        return _decode_diagnostics_object(await self._admin._request(method, path, params=params))


class AdminJobDiagnostics(GpDiagnostics):
    """Synchronous control-plane reader for ``GET /api/v1/admin/jobs/{jobId}/diagnostics``."""

    def __init__(self, admin: "HonuaAdminClient") -> None:
        super().__init__(cast("SupportsSyncRequest", _SyncAdminDiagnosticsTransport(admin)))


class AsyncAdminJobDiagnostics(AsyncGpDiagnostics):
    """Asynchronous control-plane reader for ``GET /api/v1/admin/jobs/{jobId}/diagnostics``."""

    def __init__(self, admin: "AsyncHonuaAdminClient") -> None:
        super().__init__(cast("SupportsAsyncRequest", _AsyncAdminDiagnosticsTransport(admin)))
