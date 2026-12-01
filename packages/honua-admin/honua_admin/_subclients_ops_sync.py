"""operations sub-clients (connections, styles, proposals) and mixin."""
# AUTO-GENERATED from packages/honua-admin/honua_admin/_subclients_ops_async.py
# by scripts/gen_sync.py — do not edit by hand.
# Edit the async source-of-truth and run `python scripts/gen_sync.py`.

from __future__ import annotations

from typing import cast

from ._subclient_connections import AdminConnectionsClient
from ._subclient_proposals import AdminProposalsClient
from ._subclient_styles import AdminStylesClient
from ._subclients_catalog_sync import (
    AdminFoldersClient,
    AdminLayersClient,
    AdminServicesClient,
)
from ._transport import SupportsSyncAdminLayerTransport, SupportsSyncAdminTransport

__all__ = [
    "AdminConnectionsClient",
    "AdminProposalsClient",
    "AdminStylesClient",
    "AdminSubclientsMixin",
]


class AdminSubclientsMixin:
    """Resource-scoped sub-client properties mixed into :class:`HonuaAdminClient`."""

    @property
    def services(self) -> AdminServicesClient:
        """Return the service-management sub-client."""
        return AdminServicesClient(cast("SupportsSyncAdminTransport", self))

    @property
    def layers(self) -> AdminLayersClient:
        """Return the layer-publishing and styling sub-client."""
        return AdminLayersClient(cast("SupportsSyncAdminLayerTransport", self))

    @property
    def connections(self) -> AdminConnectionsClient:
        """Return the secure-connections sub-client."""
        return AdminConnectionsClient(cast("SupportsSyncAdminTransport", self))

    @property
    def folders(self) -> AdminFoldersClient:
        """Return the catalog-folders sub-client."""
        return AdminFoldersClient(cast("SupportsSyncAdminTransport", self))

    @property
    def styles(self) -> AdminStylesClient:
        """Return the OGC and layer-styles sub-client."""
        return AdminStylesClient(cast("SupportsSyncAdminTransport", self))

    @property
    def proposals(self) -> AdminProposalsClient:
        """Return the operation-proposals sub-client."""
        return AdminProposalsClient(cast("SupportsSyncAdminTransport", self))
