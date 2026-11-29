"""Generated raw OpenAPI client for every Honua Admin REST operation."""

from __future__ import annotations

from ._async_client import AsyncRawAdminClient, AsyncRawClientOptions
from ._client import RawAdminClient, RawClientOptions
from ._codec import RawRequest, RawResponse
from .generated import (
    ADMIN_API_BASE_PATH,
    ADMIN_API_OPERATION_COUNT,
    ADMIN_API_SERVER_SHA,
    ADMIN_API_SPEC_SHA256,
    ADMIN_OPERATIONS,
    AdminOperationDescriptor,
    AdminOperationId,
)

__all__ = [
    "ADMIN_API_BASE_PATH",
    "ADMIN_API_OPERATION_COUNT",
    "ADMIN_API_SERVER_SHA",
    "ADMIN_API_SPEC_SHA256",
    "ADMIN_OPERATIONS",
    "AdminOperationDescriptor",
    "AdminOperationId",
    "AsyncRawAdminClient",
    "AsyncRawClientOptions",
    "RawAdminClient",
    "RawClientOptions",
    "RawRequest",
    "RawResponse",
]
