"""Async operations sub-clients (connections, styles, proposals) and mixin."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Unpack, cast

from ._models import (
    ConnectionTestResult,
    CreateSecureConnectionRequest,
    EncryptionValidationResult,
    KeyRotationResult,
    LayerStyleResponse,
    LayerStyleUpdateRequest,
    OgcStyleMetadata,
    OgcStylesheet,
    OgcStylesList,
    OperationProposalDetail,
    OperationProposalSummary,
    SecureConnectionDetail,
    SecureConnectionSummary,
    UpdateSecureConnectionRequest,
)
from ._subclient_options import (
    AdminCallOptions,
    AdminWriteOptions,
    ProposalListOptions,
    StylesheetOptions,
    StyleUpdateOptions,
)
from ._subclients_catalog_async import (
    AsyncAdminFoldersClient,
    AsyncAdminLayersClient,
    AsyncAdminServicesClient,
)

if TYPE_CHECKING:
    from ._async_client import AsyncHonuaAdminClient


class AsyncAdminConnectionsClient:
    """Async resource sub-client for Honua Admin secure data connections."""

    def __init__(self, client: AsyncHonuaAdminClient) -> None:
        self._client = client

    async def list(self, **options: Unpack[AdminCallOptions]) -> list[SecureConnectionSummary]:
        """List all configured secure connections."""
        return await self._client.list_connections(**options)

    async def get(
        self,
        connection_id: str,
        **options: Unpack[AdminCallOptions],
    ) -> SecureConnectionDetail:
        """Fetch detail for a single secure connection."""
        return await self._client.get_connection(connection_id, **options)

    async def create(
        self,
        request: CreateSecureConnectionRequest,
        **options: Unpack[AdminWriteOptions],
    ) -> SecureConnectionSummary:
        """Create a new secure connection."""
        return await self._client.create_connection(request, **options)

    async def test_draft(
        self,
        request: CreateSecureConnectionRequest,
        **options: Unpack[AdminWriteOptions],
    ) -> ConnectionTestResult:
        """Validate draft connection settings without persisting them."""
        return await self._client.test_draft_connection(request, **options)

    async def update(
        self,
        connection_id: str,
        request: UpdateSecureConnectionRequest,
        **options: Unpack[AdminWriteOptions],
    ) -> SecureConnectionSummary:
        """Update an existing secure connection."""
        return await self._client.update_connection(connection_id, request, **options)

    async def test(
        self,
        connection_id: str,
        **options: Unpack[AdminWriteOptions],
    ) -> ConnectionTestResult:
        """Test connectivity for a saved connection."""
        return await self._client.test_connection(connection_id, **options)

    async def delete(
        self,
        connection_id: str,
        **options: Unpack[AdminWriteOptions],
    ) -> None:
        """Delete a secure connection."""
        await self._client.delete_connection(connection_id, **options)

    async def validate_encryption(
        self,
        **options: Unpack[AdminWriteOptions],
    ) -> EncryptionValidationResult:
        """Validate stored connection encryption integrity."""
        return await self._client.validate_encryption(**options)

    async def rotate_encryption_key(
        self,
        **options: Unpack[AdminWriteOptions],
    ) -> KeyRotationResult:
        """Rotate the server connection encryption key."""
        return await self._client.rotate_encryption_key(**options)


class AsyncAdminStylesClient:
    """Async resource sub-client for OGC and layer styles."""

    def __init__(self, client: AsyncHonuaAdminClient) -> None:
        self._client = client

    async def list(self, **options: Unpack[AdminCallOptions]) -> OgcStylesList:
        """List OGC styles."""
        return await self._client.list_styles(**options)

    async def get_stylesheet(
        self,
        style_id: str,
        **options: Unpack[StylesheetOptions],
    ) -> OgcStylesheet:
        """Fetch an OGC stylesheet document."""
        return await self._client.get_stylesheet(style_id, **options)

    async def get_metadata(
        self,
        style_id: str,
        **options: Unpack[AdminCallOptions],
    ) -> OgcStyleMetadata:
        """Fetch metadata for an OGC style."""
        return await self._client.get_style_metadata(style_id, **options)

    async def update(
        self,
        style_id: str,
        style: Mapping[str, Any],
        **options: Unpack[StyleUpdateOptions],
    ) -> None:
        """Create or replace an OGC stylesheet."""
        await self._client.update_style(style_id, style, **options)

    async def get_layer_style(
        self,
        layer_id: int,
        **options: Unpack[AdminCallOptions],
    ) -> LayerStyleResponse:
        """Fetch the style definition attached to *layer_id*."""
        return await self._client.get_layer_style(layer_id, **options)

    async def update_layer_style(
        self,
        layer_id: int,
        request: LayerStyleUpdateRequest,
        **options: Unpack[AdminWriteOptions],
    ) -> LayerStyleResponse:
        """Update the style definition attached to *layer_id*."""
        return await self._client.update_layer_style(layer_id, request, **options)


class AsyncAdminProposalsClient:
    """Async resource sub-client for Honua Admin operation proposals."""

    def __init__(self, client: AsyncHonuaAdminClient) -> None:
        self._client = client

    async def list(
        self,
        **options: Unpack[ProposalListOptions],
    ) -> list[OperationProposalSummary]:
        """List operation proposals matching optional filters."""
        return await self._client.list_proposals(**options)

    async def get(
        self,
        proposal_id: str,
        **options: Unpack[AdminCallOptions],
    ) -> OperationProposalDetail:
        """Fetch detail for a single operation proposal."""
        return await self._client.get_proposal(proposal_id, **options)

    async def approve(
        self,
        proposal_id: str,
        **options: Unpack[AdminWriteOptions],
    ) -> OperationProposalDetail:
        """Approve a pending operation proposal."""
        return await self._client.approve_proposal(proposal_id, **options)

    async def reject(
        self,
        proposal_id: str,
        reason: str,
        **options: Unpack[AdminWriteOptions],
    ) -> OperationProposalDetail:
        """Reject a pending operation proposal with *reason*."""
        return await self._client.reject_proposal(proposal_id, reason, **options)


class AsyncAdminSubclientsMixin:
    """Resource-scoped sub-client properties mixed into :class:`AsyncHonuaAdminClient`."""

    @property
    def services(self) -> AsyncAdminServicesClient:
        """Return the service-management sub-client."""
        return AsyncAdminServicesClient(cast("AsyncHonuaAdminClient", self))

    @property
    def layers(self) -> AsyncAdminLayersClient:
        """Return the layer-publishing and styling sub-client."""
        return AsyncAdminLayersClient(cast("AsyncHonuaAdminClient", self))

    @property
    def connections(self) -> AsyncAdminConnectionsClient:
        """Return the secure-connections sub-client."""
        return AsyncAdminConnectionsClient(cast("AsyncHonuaAdminClient", self))

    @property
    def folders(self) -> AsyncAdminFoldersClient:
        """Return the catalog-folders sub-client."""
        return AsyncAdminFoldersClient(cast("AsyncHonuaAdminClient", self))

    @property
    def styles(self) -> AsyncAdminStylesClient:
        """Return the OGC and layer-styles sub-client."""
        return AsyncAdminStylesClient(cast("AsyncHonuaAdminClient", self))

    @property
    def proposals(self) -> AsyncAdminProposalsClient:
        """Return the operation-proposals sub-client."""
        return AsyncAdminProposalsClient(cast("AsyncHonuaAdminClient", self))
