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
from ._transport import (
    JsonEndpoint,
    RawEndpoint,
    SupportsAdminIdempotency,
    SupportsAsyncAdminTransport,
    SupportsSyncAdminTransport,
    dispatch_json_async,
    dispatch_json_sync,
    dispatch_raw_async,
    dispatch_raw_sync,
)


def _parse_connection_list(data: Any) -> list[SecureConnectionSummary]:
    if not isinstance(data, list):
        return []
    return [SecureConnectionSummary.from_dict(item) for item in data]


def _connection_path(connection_id: str) -> str:
    return f"/api/v1/admin/connections/{encode_path_segment(connection_id)}"


def _list_spec(options: AdminCallOptions) -> JsonEndpoint[list[SecureConnectionSummary]]:
    return JsonEndpoint(
        "GET",
        "/api/v1/admin/connections",
        _parse_connection_list,
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
    )


def _get_spec(connection_id: str, options: AdminCallOptions) -> JsonEndpoint[SecureConnectionDetail]:
    return JsonEndpoint(
        "GET",
        _connection_path(connection_id),
        SecureConnectionDetail.from_dict,
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
    )


def _create_spec(
    transport: SupportsAdminIdempotency,
    request: CreateSecureConnectionRequest,
    options: AdminWriteOptions,
) -> JsonEndpoint[SecureConnectionSummary]:
    return JsonEndpoint(
        "POST",
        "/api/v1/admin/connections",
        SecureConnectionSummary.from_dict,
        json_body=request.to_dict(),
        headers=transport._idempotency_headers(options.get("idempotency_key")),
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
    )


def _test_draft_spec(
    request: CreateSecureConnectionRequest, options: AdminWriteOptions
) -> JsonEndpoint[ConnectionTestResult]:
    return JsonEndpoint(
        "POST",
        "/api/v1/admin/connections/test",
        ConnectionTestResult.from_dict,
        json_body=request.to_dict(),
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
        idempotency_key=options.get("idempotency_key"),
    )


def _update_spec(
    connection_id: str,
    request: UpdateSecureConnectionRequest,
    options: AdminWriteOptions,
) -> JsonEndpoint[SecureConnectionSummary]:
    return JsonEndpoint(
        "PUT",
        _connection_path(connection_id),
        SecureConnectionSummary.from_dict,
        json_body=request.to_dict(),
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
        idempotency_key=options.get("idempotency_key"),
    )


def _test_spec(connection_id: str, options: AdminWriteOptions) -> JsonEndpoint[ConnectionTestResult]:
    return JsonEndpoint(
        "POST",
        f"{_connection_path(connection_id)}/test",
        ConnectionTestResult.from_dict,
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
        idempotency_key=options.get("idempotency_key"),
    )


def _delete_spec(connection_id: str, options: AdminWriteOptions) -> RawEndpoint[None]:
    return RawEndpoint(
        "DELETE",
        _connection_path(connection_id),
        lambda _response: None,
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
        idempotency_key=options.get("idempotency_key"),
    )


def _validate_encryption_spec(options: AdminWriteOptions) -> JsonEndpoint[EncryptionValidationResult]:
    return JsonEndpoint(
        "POST",
        "/api/v1/admin/connections/encryption/validate",
        EncryptionValidationResult.from_dict,
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
        idempotency_key=options.get("idempotency_key"),
    )


def _rotate_encryption_key_spec(options: AdminWriteOptions) -> JsonEndpoint[KeyRotationResult]:
    return JsonEndpoint(
        "POST",
        "/api/v1/admin/connections/encryption/rotate-key",
        KeyRotationResult.from_dict,
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
        idempotency_key=options.get("idempotency_key"),
    )


class AdminConnectionsClient:
    """Resource sub-client for Honua Admin secure data connections."""

    def __init__(self, client: SupportsSyncAdminTransport) -> None:
        self._client = client

    def list(self, **options: Unpack[AdminCallOptions]) -> list[SecureConnectionSummary]:
        """List all configured secure connections."""
        return dispatch_json_sync(self._client, _list_spec(options))

    def get(self, connection_id: str, **options: Unpack[AdminCallOptions]) -> SecureConnectionDetail:
        """Fetch detail for a single secure connection."""
        return dispatch_json_sync(self._client, _get_spec(connection_id, options))

    def create(
        self, request: CreateSecureConnectionRequest, **options: Unpack[AdminWriteOptions]
    ) -> SecureConnectionSummary:
        """Create a new secure connection."""
        return dispatch_json_sync(self._client, _create_spec(self._client, request, options))

    def test_draft(
        self, request: CreateSecureConnectionRequest, **options: Unpack[AdminWriteOptions]
    ) -> ConnectionTestResult:
        """Validate draft connection settings without persisting them."""
        return dispatch_json_sync(self._client, _test_draft_spec(request, options))

    def update(
        self, connection_id: str, request: UpdateSecureConnectionRequest, **options: Unpack[AdminWriteOptions]
    ) -> SecureConnectionSummary:
        """Update an existing secure connection."""
        return dispatch_json_sync(self._client, _update_spec(connection_id, request, options))

    def test(self, connection_id: str, **options: Unpack[AdminWriteOptions]) -> ConnectionTestResult:
        """Test connectivity for a saved connection."""
        return dispatch_json_sync(self._client, _test_spec(connection_id, options))

    def delete(self, connection_id: str, **options: Unpack[AdminWriteOptions]) -> None:
        """Delete a secure connection."""
        dispatch_raw_sync(self._client, _delete_spec(connection_id, options))

    def validate_encryption(self, **options: Unpack[AdminWriteOptions]) -> EncryptionValidationResult:
        """Validate stored connection encryption integrity."""
        return dispatch_json_sync(self._client, _validate_encryption_spec(options))

    def rotate_encryption_key(self, **options: Unpack[AdminWriteOptions]) -> KeyRotationResult:
        """Rotate the server connection encryption key."""
        return dispatch_json_sync(self._client, _rotate_encryption_key_spec(options))


class AsyncAdminConnectionsClient:
    """Async resource sub-client for Honua Admin secure data connections."""

    def __init__(self, client: SupportsAsyncAdminTransport) -> None:
        self._client = client

    async def list(self, **options: Unpack[AdminCallOptions]) -> list[SecureConnectionSummary]:
        """List all configured secure connections."""
        return await dispatch_json_async(self._client, _list_spec(options))

    async def get(self, connection_id: str, **options: Unpack[AdminCallOptions]) -> SecureConnectionDetail:
        """Fetch detail for a single secure connection."""
        return await dispatch_json_async(self._client, _get_spec(connection_id, options))

    async def create(
        self, request: CreateSecureConnectionRequest, **options: Unpack[AdminWriteOptions]
    ) -> SecureConnectionSummary:
        """Create a new secure connection."""
        return await dispatch_json_async(self._client, _create_spec(self._client, request, options))

    async def test_draft(
        self, request: CreateSecureConnectionRequest, **options: Unpack[AdminWriteOptions]
    ) -> ConnectionTestResult:
        """Validate draft connection settings without persisting them."""
        return await dispatch_json_async(self._client, _test_draft_spec(request, options))

    async def update(
        self, connection_id: str, request: UpdateSecureConnectionRequest, **options: Unpack[AdminWriteOptions]
    ) -> SecureConnectionSummary:
        """Update an existing secure connection."""
        return await dispatch_json_async(self._client, _update_spec(connection_id, request, options))

    async def test(self, connection_id: str, **options: Unpack[AdminWriteOptions]) -> ConnectionTestResult:
        """Test connectivity for a saved connection."""
        return await dispatch_json_async(self._client, _test_spec(connection_id, options))

    async def delete(self, connection_id: str, **options: Unpack[AdminWriteOptions]) -> None:
        """Delete a secure connection."""
        await dispatch_raw_async(self._client, _delete_spec(connection_id, options))

    async def validate_encryption(self, **options: Unpack[AdminWriteOptions]) -> EncryptionValidationResult:
        """Validate stored connection encryption integrity."""
        return await dispatch_json_async(self._client, _validate_encryption_spec(options))

    async def rotate_encryption_key(self, **options: Unpack[AdminWriteOptions]) -> KeyRotationResult:
        """Rotate the server connection encryption key."""
        return await dispatch_json_async(self._client, _rotate_encryption_key_spec(options))
