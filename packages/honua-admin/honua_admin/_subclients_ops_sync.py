"""operations sub-clients (connections, styles, proposals) and mixin."""
# AUTO-GENERATED from packages/honua-admin/honua_admin/_subclients_ops_async.py
# by scripts/gen_sync.py — do not edit by hand.
# Edit the async source-of-truth and run `python scripts/gen_sync.py`.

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
from ._subclients_catalog_sync import (
    AdminFoldersClient,
    AdminLayersClient,
    AdminServicesClient,
)

if TYPE_CHECKING:
    from ._client import HonuaAdminClient


class AdminConnectionsClient:
    """Async resource sub-client for Honua Admin secure data connections."""

    def __init__(self, client: HonuaAdminClient) -> None:
        self._client = client

    def list(self, **options: Unpack[AdminCallOptions]) -> list[SecureConnectionSummary]:
        """List all configured secure connections."""
        return self._client.list_connections(**options)

    def get(
        self,
        connection_id: str,
        **options: Unpack[AdminCallOptions],
    ) -> SecureConnectionDetail:
        """Fetch detail for a single secure connection."""
        return self._client.get_connection(connection_id, **options)

    def create(
        self,
        request: CreateSecureConnectionRequest,
        **options: Unpack[AdminWriteOptions],
    ) -> SecureConnectionSummary:
        """Create a new secure connection."""
        return self._client.create_connection(request, **options)

    def test_draft(
        self,
        request: CreateSecureConnectionRequest,
        **options: Unpack[AdminWriteOptions],
    ) -> ConnectionTestResult:
        """Validate draft connection settings without persisting them."""
        return self._client.test_draft_connection(request, **options)

    def update(
        self,
        connection_id: str,
        request: UpdateSecureConnectionRequest,
        **options: Unpack[AdminWriteOptions],
    ) -> SecureConnectionSummary:
        """Update an existing secure connection."""
        return self._client.update_connection(connection_id, request, **options)

    def test(
        self,
        connection_id: str,
        **options: Unpack[AdminWriteOptions],
    ) -> ConnectionTestResult:
        """Test connectivity for a saved connection."""
        return self._client.test_connection(connection_id, **options)

    def delete(
        self,
        connection_id: str,
        **options: Unpack[AdminWriteOptions],
    ) -> None:
        """Delete a secure connection."""
        self._client.delete_connection(connection_id, **options)

    def validate_encryption(
        self,
        **options: Unpack[AdminWriteOptions],
    ) -> EncryptionValidationResult:
        """Validate stored connection encryption integrity."""
        return self._client.validate_encryption(**options)

    def rotate_encryption_key(
        self,
        **options: Unpack[AdminWriteOptions],
    ) -> KeyRotationResult:
        """Rotate the server connection encryption key."""
        return self._client.rotate_encryption_key(**options)


class AdminStylesClient:
    """Async resource sub-client for OGC and layer styles."""

    def __init__(self, client: HonuaAdminClient) -> None:
        self._client = client

    def list(self, **options: Unpack[AdminCallOptions]) -> OgcStylesList:
        """List OGC styles."""
        return self._client.list_styles(**options)

    def get_stylesheet(
        self,
        style_id: str,
        **options: Unpack[StylesheetOptions],
    ) -> OgcStylesheet:
        """Fetch an OGC stylesheet document."""
        return self._client.get_stylesheet(style_id, **options)

    def get_metadata(
        self,
        style_id: str,
        **options: Unpack[AdminCallOptions],
    ) -> OgcStyleMetadata:
        """Fetch metadata for an OGC style."""
        return self._client.get_style_metadata(style_id, **options)

    def update(
        self,
        style_id: str,
        style: Mapping[str, Any],
        **options: Unpack[StyleUpdateOptions],
    ) -> None:
        """Create or replace an OGC stylesheet."""
        self._client.update_style(style_id, style, **options)

    def get_layer_style(
        self,
        layer_id: int,
        **options: Unpack[AdminCallOptions],
    ) -> LayerStyleResponse:
        """Fetch the style definition attached to *layer_id*."""
        return self._client.get_layer_style(layer_id, **options)

    def update_layer_style(
        self,
        layer_id: int,
        request: LayerStyleUpdateRequest,
        **options: Unpack[AdminWriteOptions],
    ) -> LayerStyleResponse:
        """Update the style definition attached to *layer_id*."""
        return self._client.update_layer_style(layer_id, request, **options)


class AdminProposalsClient:
    """Async resource sub-client for Honua Admin operation proposals."""

    def __init__(self, client: HonuaAdminClient) -> None:
        self._client = client

    def list(
        self,
        **options: Unpack[ProposalListOptions],
    ) -> list[OperationProposalSummary]:
        """List operation proposals matching optional filters."""
        return self._client.list_proposals(**options)

    def get(
        self,
        proposal_id: str,
        **options: Unpack[AdminCallOptions],
    ) -> OperationProposalDetail:
        """Fetch detail for a single operation proposal."""
        return self._client.get_proposal(proposal_id, **options)

    def approve(
        self,
        proposal_id: str,
        **options: Unpack[AdminWriteOptions],
    ) -> OperationProposalDetail:
        """Approve a pending operation proposal."""
        return self._client.approve_proposal(proposal_id, **options)

    def reject(
        self,
        proposal_id: str,
        reason: str,
        **options: Unpack[AdminWriteOptions],
    ) -> OperationProposalDetail:
        """Reject a pending operation proposal with *reason*."""
        return self._client.reject_proposal(proposal_id, reason, **options)


class AdminSubclientsMixin:
    """Resource-scoped sub-client properties mixed into :class:`HonuaAdminClient`."""

    @property
    def services(self) -> AdminServicesClient:
        """Return the service-management sub-client."""
        return AdminServicesClient(cast("HonuaAdminClient", self))

    @property
    def layers(self) -> AdminLayersClient:
        """Return the layer-publishing and styling sub-client."""
        return AdminLayersClient(cast("HonuaAdminClient", self))

    @property
    def connections(self) -> AdminConnectionsClient:
        """Return the secure-connections sub-client."""
        return AdminConnectionsClient(cast("HonuaAdminClient", self))

    @property
    def folders(self) -> AdminFoldersClient:
        """Return the catalog-folders sub-client."""
        return AdminFoldersClient(cast("HonuaAdminClient", self))

    @property
    def styles(self) -> AdminStylesClient:
        """Return the OGC and layer-styles sub-client."""
        return AdminStylesClient(cast("HonuaAdminClient", self))

    @property
    def proposals(self) -> AdminProposalsClient:
        """Return the operation-proposals sub-client."""
        return AdminProposalsClient(cast("HonuaAdminClient", self))
