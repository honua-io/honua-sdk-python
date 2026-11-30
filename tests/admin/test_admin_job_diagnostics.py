"""Tests for HonuaAdminClient.job_diagnostics() and data-plane gp/workflow deprecation boundaries."""

from __future__ import annotations

import warnings
from typing import Any

import httpx
import pytest

from honua_admin import (
    AdminJobDiagnostics,
    AsyncAdminJobDiagnostics,
    AsyncHonuaAdminClient,
    HonuaAdminClient,
    JobDiagnostics,
)
from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.gp_diagnostics import SCHEMA_ID, AsyncGpDiagnostics, GpDiagnostics, GpDiagnosticsContractError


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _diagnostics_page(cursor: str | None = None, *, next_cursor: str | None = None) -> dict[str, Any]:
    return {
        "schema": SCHEMA_ID,
        "jobId": "job-42",
        "lifecycle": {"status": "Running", "phase": "running"},
        "attempt": {"number": 1, "maxAttempts": 3, "retry": {"allowed": False}},
        "worker": {"liveness": "alive", "livenessReason": "heartbeat fresh"},
        "release": {"state": "complete"},
        "artifacts": {"state": "pending", "expiredCount": 0, "availableCount": 0, "unavailableCount": 0},
        "events": {
            "state": "available",
            "truncated": next_cursor is not None,
            "firstCursor": "start",
            "nextCursor": next_cursor,
            "items": [
                {
                    "timestamp": "2026-10-23T00:00:00Z",
                    "level": "Info",
                    "message": f"cursor={cursor or 'tail'}",
                }
            ],
        },
        "evidence": {"missing": [], "truncated": [], "notes": []},
    }


def _diagnostics_handler(request: httpx.Request) -> httpx.Response:
    assert request.url.path == "/api/v1/admin/jobs/job-42/diagnostics"
    assert request.headers.get("X-API-Key") == "admin-secret"
    cursor = request.url.params.get("eventCursor")
    if cursor == "start":
        return httpx.Response(200, json=_diagnostics_page("start", next_cursor="c2"))
    if cursor == "c2":
        return httpx.Response(200, json=_diagnostics_page("c2", next_cursor=None))
    return httpx.Response(200, json=_diagnostics_page(None))


def test_admin_job_diagnostics_sync() -> None:
    transport = httpx.MockTransport(_diagnostics_handler)
    with HonuaAdminClient("https://admin.example.test", api_key="admin-secret", transport=transport) as admin:
        reader = admin.job_diagnostics()
        assert isinstance(reader, AdminJobDiagnostics)
        assert isinstance(reader, GpDiagnostics)
        tail = reader.diagnostics("job-42", events=10)
        assert isinstance(tail, JobDiagnostics)
        assert tail.job_id == "job-42" and tail.events.items[0].message == "cursor=tail"
        pages = list(reader.iter_event_pages("job-42", events=10))

    assert [p.events.items[0].message for p in pages] == ["cursor=start", "cursor=c2"]


@pytest.mark.anyio
async def test_admin_job_diagnostics_async() -> None:
    transport = httpx.MockTransport(_diagnostics_handler)
    async with AsyncHonuaAdminClient("https://admin.example.test", api_key="admin-secret", transport=transport) as admin:
        reader = admin.job_diagnostics()
        assert isinstance(reader, AsyncAdminJobDiagnostics)
        assert isinstance(reader, AsyncGpDiagnostics)
        tail = await reader.diagnostics("job-42", events=10)
        assert tail.job_id == "job-42"
        pages = [page async for page in reader.iter_event_pages("job-42", events=10)]

    assert [p.events.items[0].message for p in pages] == ["cursor=start", "cursor=c2"]


@pytest.mark.parametrize("response", [httpx.Response(200, content=b""), httpx.Response(200, text="not-json"), httpx.Response(200, json=[1, 2])])
def test_admin_job_diagnostics_rejects_malformed_bodies(response: httpx.Response) -> None:
    with HonuaAdminClient("https://admin.example.test", transport=httpx.MockTransport(lambda _: response)) as admin:
        with pytest.raises(GpDiagnosticsContractError):
            admin.job_diagnostics().diagnostics("job-42")


def test_data_plane_job_diagnostics_alias_and_deprecation_warnings_sync() -> None:
    transport = httpx.MockTransport(_diagnostics_handler)
    with HonuaClient("https://admin.example.test", api_key="admin-secret", transport=transport) as client:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            diag = client.job_diagnostics()
            assert isinstance(diag, GpDiagnostics)
            assert diag.diagnostics("job-42").job_id == "job-42"
        assert not caught

        with pytest.warns(DeprecationWarning, match=r"geoprocessing\(\).*job_diagnostics\(\)"):
            legacy = client.gp
        assert isinstance(legacy, GpDiagnostics)

        with pytest.warns(DeprecationWarning, match="/api/v1/console"):
            client.workflow()


@pytest.mark.anyio
async def test_data_plane_job_diagnostics_alias_and_deprecation_warnings_async() -> None:
    transport = httpx.MockTransport(_diagnostics_handler)
    async with AsyncHonuaClient("https://admin.example.test", api_key="admin-secret", transport=transport) as client:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            diag = client.job_diagnostics()
            assert isinstance(diag, AsyncGpDiagnostics)
            assert (await diag.diagnostics("job-42")).job_id == "job-42"
        assert not caught

        with pytest.warns(DeprecationWarning, match=r"geoprocessing\(\).*job_diagnostics\(\)"):
            legacy = client.gp
        assert isinstance(legacy, AsyncGpDiagnostics)

        with pytest.warns(DeprecationWarning, match="/api/v1/console"):
            client.workflow()
