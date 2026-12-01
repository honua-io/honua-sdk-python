"""Async operations sub-clients (connections, styles, proposals) and mixin."""

from __future__ import annotations

from typing import cast

from ._subclient_connections import AsyncAdminConnectionsClient
from ._subclient_proposals import AsyncAdminProposalsClient
from ._subclient_styles import AsyncAdminStylesClient
from ._subclients_catalog_async import (
    AsyncAdminFoldersClient,
    AsyncAdminLayersClient,
    AsyncAdminServicesClient,
)
from ._transport import SupportsAsyncAdminLayerTransport, SupportsAsyncAdminTransport

__all__ = [
    "AsyncAdminConnectionsClient",
    "AsyncAdminProposalsClient",
    "AsyncAdminStylesClient",
    "AsyncAdminSubclientsMixin",
]


class AsyncAdminSubclientsMixin:
    """Resource-scoped sub-client properties mixed into :class:`AsyncHonuaAdminClient`."""

    @property
    def services(self) -> AsyncAdminServicesClient:
        """Return the service-management sub-client."""
        return AsyncAdminServicesClient(cast("SupportsAsyncAdminTransport", self))

    @property
    def layers(self) -> AsyncAdminLayersClient:
        """Return the layer-publishing and styling sub-client."""
        return AsyncAdminLayersClient(cast("SupportsAsyncAdminLayerTransport", self))

    @property
    def connections(self) -> AsyncAdminConnectionsClient:
        """Return the secure-connections sub-client."""
        return AsyncAdminConnectionsClient(cast("SupportsAsyncAdminTransport", self))

    @property
    def folders(self) -> AsyncAdminFoldersClient:
        """Return the catalog-folders sub-client."""
        return AsyncAdminFoldersClient(cast("SupportsAsyncAdminTransport", self))

    @property
    def styles(self) -> AsyncAdminStylesClient:
        """Return the OGC and layer-styles sub-client."""
        return AsyncAdminStylesClient(cast("SupportsAsyncAdminTransport", self))

    @property
    def proposals(self) -> AsyncAdminProposalsClient:
        """Return the operation-proposals sub-client."""
        return AsyncAdminProposalsClient(cast("SupportsAsyncAdminTransport", self))
