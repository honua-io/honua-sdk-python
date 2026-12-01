"""Domain sub-clients (sync & async) for Honua Admin operation proposals."""

from __future__ import annotations

from typing import Any, Unpack

from honua_sdk.http import encode_path_segment

from ._models import OperationProposalDetail, OperationProposalSummary
from ._subclient_options import AdminCallOptions, AdminWriteOptions, ProposalListOptions
from ._transport import SupportsAsyncAdminTransport, SupportsSyncAdminTransport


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


class AdminProposalsClient:
    """Resource sub-client for Honua Admin operation proposals."""

    def __init__(self, client: SupportsSyncAdminTransport) -> None:
        self._client = client

    def list(
        self,
        **options: Unpack[ProposalListOptions],
    ) -> list[OperationProposalSummary]:
        """List operation proposals matching optional filters."""
        data = self._client._request_json(
            "GET",
            "/api/v1/admin/proposals",
            params=_proposal_list_params(options),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return _parse_proposal_list(data)

    def get(
        self,
        proposal_id: str,
        **options: Unpack[AdminCallOptions],
    ) -> OperationProposalDetail:
        """Fetch detail for a single operation proposal."""
        data = self._client._request_json(
            "GET",
            _proposal_path(proposal_id),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return OperationProposalDetail.from_dict(data)

    def approve(
        self,
        proposal_id: str,
        **options: Unpack[AdminWriteOptions],
    ) -> OperationProposalDetail:
        """Approve a pending operation proposal."""
        data = self._client._request_json(
            "POST",
            f"{_proposal_path(proposal_id)}/approve",
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )
        return OperationProposalDetail.from_dict(data)

    def reject(
        self,
        proposal_id: str,
        reason: str,
        **options: Unpack[AdminWriteOptions],
    ) -> OperationProposalDetail:
        """Reject a pending operation proposal with *reason*."""
        data = self._client._request_json(
            "POST",
            f"{_proposal_path(proposal_id)}/reject",
            json_body={"reason": reason},
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )
        return OperationProposalDetail.from_dict(data)


class AsyncAdminProposalsClient:
    """Async resource sub-client for Honua Admin operation proposals."""

    def __init__(self, client: SupportsAsyncAdminTransport) -> None:
        self._client = client

    async def list(
        self,
        **options: Unpack[ProposalListOptions],
    ) -> list[OperationProposalSummary]:
        """List operation proposals matching optional filters."""
        data = await self._client._request_json(
            "GET",
            "/api/v1/admin/proposals",
            params=_proposal_list_params(options),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return _parse_proposal_list(data)

    async def get(
        self,
        proposal_id: str,
        **options: Unpack[AdminCallOptions],
    ) -> OperationProposalDetail:
        """Fetch detail for a single operation proposal."""
        data = await self._client._request_json(
            "GET",
            _proposal_path(proposal_id),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return OperationProposalDetail.from_dict(data)

    async def approve(
        self,
        proposal_id: str,
        **options: Unpack[AdminWriteOptions],
    ) -> OperationProposalDetail:
        """Approve a pending operation proposal."""
        data = await self._client._request_json(
            "POST",
            f"{_proposal_path(proposal_id)}/approve",
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )
        return OperationProposalDetail.from_dict(data)

    async def reject(
        self,
        proposal_id: str,
        reason: str,
        **options: Unpack[AdminWriteOptions],
    ) -> OperationProposalDetail:
        """Reject a pending operation proposal with *reason*."""
        data = await self._client._request_json(
            "POST",
            f"{_proposal_path(proposal_id)}/reject",
            json_body={"reason": reason},
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )
        return OperationProposalDetail.from_dict(data)
