"""Domain sub-clients (sync & async) for Honua Admin secure data connections."""

from __future__ import annotations

from typing import Any, Unpack

from honua_sdk.http import encode_path_segment

from ._models import (
    ConnectionTestResult,
    CreateSecureConnectionRequest,
    EncryptionValidationResult,
    KeyRotationResult,
    SecureConnectionDetail,
    SecureConnectionSummary,
    UpdateSecureConnectionRequest,
)
from ._subclient_options import AdminCallOptions, AdminWriteOptions
from ._transport import SupportsAsyncAdminTransport, SupportsSyncAdminTransport


def _parse_connection_list(data: Any) -> list[SecureConnectionSummary]:
    if not isinstance(data, list):
        return []
    return [SecureConnectionSummary.from_dict(item) for item in data]


def _connection_path(connection_id: str) -> str:
    return f"/api/v1/admin/connections/{encode_path_segment(connection_id)}"


class AdminConnectionsClient:
    """Resource sub-client for Honua Admin secure data connections."""

    def __init__(self, client: SupportsSyncAdminTransport) -> None:
        self._client = client

    def list(self, **options: Unpack[AdminCallOptions]) -> list[SecureConnectionSummary]:
        """List all configured secure connections."""
        data = self._client._request_json(
            "GET",
            "/api/v1/admin/connections",
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return _parse_connection_list(data)

    def get(
        self,
        connection_id: str,
        **options: Unpack[AdminCallOptions],
    ) -> SecureConnectionDetail:
        """Fetch detail for a single secure connection."""
        data = self._client._request_json(
            "GET",
            _connection_path(connection_id),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return SecureConnectionDetail.from_dict(data)

    def create(
        self,
        request: CreateSecureConnectionRequest,
        **options: Unpack[AdminWriteOptions],
    ) -> SecureConnectionSummary:
        """Create a new secure connection."""
        data = self._client._request_json(
            "POST",
            "/api/v1/admin/connections",
            json_body=request.to_dict(),
            headers=self._client._idempotency_headers(options.get("idempotency_key")),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return SecureConnectionSummary.from_dict(data)

    def test_draft(
        self,
        request: CreateSecureConnectionRequest,
        **options: Unpack[AdminWriteOptions],
    ) -> ConnectionTestResult:
        """Validate draft connection settings without persisting them."""
        data = self._client._request_json(
            "POST",
            "/api/v1/admin/connections/test",
            json_body=request.to_dict(),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )
        return ConnectionTestResult.from_dict(data)

    def update(
        self,
        connection_id: str,
        request: UpdateSecureConnectionRequest,
        **options: Unpack[AdminWriteOptions],
    ) -> SecureConnectionSummary:
        """Update an existing secure connection."""
        data = self._client._request_json(
            "PUT",
            _connection_path(connection_id),
            json_body=request.to_dict(),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )
        return SecureConnectionSummary.from_dict(data)

    def test(
        self,
        connection_id: str,
        **options: Unpack[AdminWriteOptions],
    ) -> ConnectionTestResult:
        """Test connectivity for a saved connection."""
        data = self._client._request_json(
            "POST",
            f"{_connection_path(connection_id)}/test",
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )
        return ConnectionTestResult.from_dict(data)

    def delete(
        self,
        connection_id: str,
        **options: Unpack[AdminWriteOptions],
    ) -> None:
        """Delete a secure connection."""
        self._client._request(
            "DELETE",
            _connection_path(connection_id),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )

    def validate_encryption(
        self,
        **options: Unpack[AdminWriteOptions],
    ) -> EncryptionValidationResult:
        """Validate stored connection encryption integrity."""
        data = self._client._request_json(
            "POST",
            "/api/v1/admin/connections/encryption/validate",
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )
        return EncryptionValidationResult.from_dict(data)

    def rotate_encryption_key(
        self,
        **options: Unpack[AdminWriteOptions],
    ) -> KeyRotationResult:
        """Rotate the server connection encryption key."""
        data = self._client._request_json(
            "POST",
            "/api/v1/admin/connections/encryption/rotate-key",
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )
        return KeyRotationResult.from_dict(data)


class AsyncAdminConnectionsClient:
    """Async resource sub-client for Honua Admin secure data connections."""

    def __init__(self, client: SupportsAsyncAdminTransport) -> None:
        self._client = client

    async def list(self, **options: Unpack[AdminCallOptions]) -> list[SecureConnectionSummary]:
        """List all configured secure connections."""
        data = await self._client._request_json(
            "GET",
            "/api/v1/admin/connections",
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return _parse_connection_list(data)

    async def get(
        self,
        connection_id: str,
        **options: Unpack[AdminCallOptions],
    ) -> SecureConnectionDetail:
        """Fetch detail for a single secure connection."""
        data = await self._client._request_json(
            "GET",
            _connection_path(connection_id),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return SecureConnectionDetail.from_dict(data)

    async def create(
        self,
        request: CreateSecureConnectionRequest,
        **options: Unpack[AdminWriteOptions],
    ) -> SecureConnectionSummary:
        """Create a new secure connection."""
        data = await self._client._request_json(
            "POST",
            "/api/v1/admin/connections",
            json_body=request.to_dict(),
            headers=self._client._idempotency_headers(options.get("idempotency_key")),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return SecureConnectionSummary.from_dict(data)

    async def test_draft(
        self,
        request: CreateSecureConnectionRequest,
        **options: Unpack[AdminWriteOptions],
    ) -> ConnectionTestResult:
        """Validate draft connection settings without persisting them."""
        data = await self._client._request_json(
            "POST",
            "/api/v1/admin/connections/test",
            json_body=request.to_dict(),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )
        return ConnectionTestResult.from_dict(data)

    async def update(
        self,
        connection_id: str,
        request: UpdateSecureConnectionRequest,
        **options: Unpack[AdminWriteOptions],
    ) -> SecureConnectionSummary:
        """Update an existing secure connection."""
        data = await self._client._request_json(
            "PUT",
            _connection_path(connection_id),
            json_body=request.to_dict(),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )
        return SecureConnectionSummary.from_dict(data)

    async def test(
        self,
        connection_id: str,
        **options: Unpack[AdminWriteOptions],
    ) -> ConnectionTestResult:
        """Test connectivity for a saved connection."""
        data = await self._client._request_json(
            "POST",
            f"{_connection_path(connection_id)}/test",
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )
        return ConnectionTestResult.from_dict(data)

    async def delete(
        self,
        connection_id: str,
        **options: Unpack[AdminWriteOptions],
    ) -> None:
        """Delete a secure connection."""
        await self._client._request(
            "DELETE",
            _connection_path(connection_id),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )

    async def validate_encryption(
        self,
        **options: Unpack[AdminWriteOptions],
    ) -> EncryptionValidationResult:
        """Validate stored connection encryption integrity."""
        data = await self._client._request_json(
            "POST",
            "/api/v1/admin/connections/encryption/validate",
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )
        return EncryptionValidationResult.from_dict(data)

    async def rotate_encryption_key(
        self,
        **options: Unpack[AdminWriteOptions],
    ) -> KeyRotationResult:
        """Rotate the server connection encryption key."""
        data = await self._client._request_json(
            "POST",
            "/api/v1/admin/connections/encryption/rotate-key",
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )
        return KeyRotationResult.from_dict(data)
