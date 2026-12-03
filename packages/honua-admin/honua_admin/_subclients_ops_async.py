"""Async operations sub-clients (connections, styles, proposals) and mixin."""

from __future__ import annotations

from ._subclient_connections import AsyncAdminConnectionsClient
from ._subclient_proposals import AsyncAdminProposalsClient
from ._subclient_styles import AsyncAdminStylesClient
from ._subclients_catalog_async import (
    AsyncAdminFoldersClient,
    AsyncAdminLayersClient,
    AsyncAdminServicesClient,
)
from ._transport import SupportsAsyncAdminLayerTransport, SupportsAsyncAdminTransport
from .alerts import AsyncAlertsClient
from .schedules import AsyncSchedulesClient
from .webhooks import AsyncWebhookChannelsClient

__all__ = [
    "AsyncAdminConnectionsClient",
    "AsyncAdminProposalsClient",
    "AsyncAdminStylesClient",
    "AsyncAdminSubclientsMixin",
    "AsyncAlertsClient",
    "AsyncSchedulesClient",
    "AsyncWebhookChannelsClient",
]


class AsyncAdminSubclientsMixin:
    """Resource-scoped sub-client properties mixed into :class:`AsyncHonuaAdminClient`."""

    @property
    def services(self: SupportsAsyncAdminTransport) -> AsyncAdminServicesClient:
        """Return the service-management sub-client."""
        return AsyncAdminServicesClient(self)

    @property
    def layers(self: SupportsAsyncAdminLayerTransport) -> AsyncAdminLayersClient:
        """Return the layer-publishing and styling sub-client."""
        return AsyncAdminLayersClient(self)

    @property
    def connections(self: SupportsAsyncAdminTransport) -> AsyncAdminConnectionsClient:
        """Return the secure-connections sub-client."""
        return AsyncAdminConnectionsClient(self)

    @property
    def folders(self: SupportsAsyncAdminTransport) -> AsyncAdminFoldersClient:
        """Return the catalog-folders sub-client."""
        return AsyncAdminFoldersClient(self)

    @property
    def styles(self: SupportsAsyncAdminTransport) -> AsyncAdminStylesClient:
        """Return the OGC and layer-styles sub-client."""
        return AsyncAdminStylesClient(self)

    @property
    def proposals(self: SupportsAsyncAdminTransport) -> AsyncAdminProposalsClient:
        """Return the operation-proposals sub-client."""
        return AsyncAdminProposalsClient(self)

    @property
    def alerts(self: SupportsAsyncAdminTransport) -> AsyncAlertsClient:
        """Return the alert zones, rules, and incident-lifecycle sub-client."""
        return AsyncAlertsClient(self)

    @property
    def webhooks(self: SupportsAsyncAdminTransport) -> AsyncWebhookChannelsClient:
        """Return the alert webhook and notification channels sub-client."""
        return AsyncWebhookChannelsClient(self)

    @property
    def schedules(self: SupportsAsyncAdminTransport) -> AsyncSchedulesClient:
        """Return the scheduled Share exports sub-client."""
        return AsyncSchedulesClient(self)
