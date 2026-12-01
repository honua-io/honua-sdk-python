"""Domain sub-clients (sync & async) for Honua Admin operation proposals."""

from __future__ import annotations

from typing import Any, Unpack

from honua_sdk.http import encode_path_segment

from ._models import OperationProposalDetail, OperationProposalSummary
from ._subclient_options import AdminCallOptions, AdminWriteOptions, ProposalListOptions
from ._transport import (
    JsonEndpoint,
    SupportsAsyncAdminTransport,
    SupportsSyncAdminTransport,
    dispatch_json_async,
    dispatch_json_sync,
)


def _proposal_list_params(options: ProposalListOptions) -> dict[str, str] | None:
    params = {
        key: value
        for key, value in (
            ("status", options.get("status")),
            ("kind", options.get("kind")),
            ("requestedBy", options.get("requested_by")),
        )
        if value is not None
    }
    return params or None


def _parse_proposal_list(data: Any) -> list[OperationProposalSummary]:
    rows = data.get("proposals") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return []
    return [OperationProposalSummary.from_dict(row) for row in rows if isinstance(row, dict)]


def _proposal_path(proposal_id: str) -> str:
    return f"/api/v1/admin/proposals/{encode_path_segment(proposal_id)}"


def _list_spec(options: ProposalListOptions) -> JsonEndpoint[list[OperationProposalSummary]]:
    return JsonEndpoint(
        "GET",
        "/api/v1/admin/proposals",
        _parse_proposal_list,
        params=_proposal_list_params(options),
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
    )


def _get_spec(proposal_id: str, options: AdminCallOptions) -> JsonEndpoint[OperationProposalDetail]:
    return JsonEndpoint(
        "GET",
        _proposal_path(proposal_id),
        OperationProposalDetail.from_dict,
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
    )


def _approve_spec(proposal_id: str, options: AdminWriteOptions) -> JsonEndpoint[OperationProposalDetail]:
    return JsonEndpoint(
        "POST",
        f"{_proposal_path(proposal_id)}/approve",
        OperationProposalDetail.from_dict,
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
        idempotency_key=options.get("idempotency_key"),
    )


def _reject_spec(
    proposal_id: str, reason: str, options: AdminWriteOptions
) -> JsonEndpoint[OperationProposalDetail]:
    return JsonEndpoint(
        "POST",
        f"{_proposal_path(proposal_id)}/reject",
        OperationProposalDetail.from_dict,
        json_body={"reason": reason},
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
        idempotency_key=options.get("idempotency_key"),
    )


class AdminProposalsClient:
    """Resource sub-client for Honua Admin operation proposals."""

    def __init__(self, client: SupportsSyncAdminTransport) -> None:
        self._client = client

    def list(self, **options: Unpack[ProposalListOptions]) -> list[OperationProposalSummary]:
        """List operation proposals matching optional filters."""
        return dispatch_json_sync(self._client, _list_spec(options))

    def get(self, proposal_id: str, **options: Unpack[AdminCallOptions]) -> OperationProposalDetail:
        """Fetch detail for a single operation proposal."""
        return dispatch_json_sync(self._client, _get_spec(proposal_id, options))

    def approve(self, proposal_id: str, **options: Unpack[AdminWriteOptions]) -> OperationProposalDetail:
        """Approve a pending operation proposal."""
        return dispatch_json_sync(self._client, _approve_spec(proposal_id, options))

    def reject(self, proposal_id: str, reason: str, **options: Unpack[AdminWriteOptions]) -> OperationProposalDetail:
        """Reject a pending operation proposal with *reason*."""
        return dispatch_json_sync(self._client, _reject_spec(proposal_id, reason, options))


class AsyncAdminProposalsClient:
    """Async resource sub-client for Honua Admin operation proposals."""

    def __init__(self, client: SupportsAsyncAdminTransport) -> None:
        self._client = client

    async def list(self, **options: Unpack[ProposalListOptions]) -> list[OperationProposalSummary]:
        """List operation proposals matching optional filters."""
        return await dispatch_json_async(self._client, _list_spec(options))

    async def get(self, proposal_id: str, **options: Unpack[AdminCallOptions]) -> OperationProposalDetail:
        """Fetch detail for a single operation proposal."""
        return await dispatch_json_async(self._client, _get_spec(proposal_id, options))

    async def approve(self, proposal_id: str, **options: Unpack[AdminWriteOptions]) -> OperationProposalDetail:
        """Approve a pending operation proposal."""
        return await dispatch_json_async(self._client, _approve_spec(proposal_id, options))

    async def reject(
        self, proposal_id: str, reason: str, **options: Unpack[AdminWriteOptions]
    ) -> OperationProposalDetail:
        """Reject a pending operation proposal with *reason*."""
        return await dispatch_json_async(self._client, _reject_spec(proposal_id, reason, options))
