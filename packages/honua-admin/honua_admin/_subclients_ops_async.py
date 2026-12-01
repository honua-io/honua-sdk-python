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

    @property
    def alerts(self) -> AsyncAlertsClient:
        """Return the alert zones, rules, and incident-lifecycle sub-client."""
        return AsyncAlertsClient(cast("SupportsAsyncAdminTransport", self))

    @property
    def webhooks(self) -> AsyncWebhookChannelsClient:
        """Return the alert webhook and notification channels sub-client."""
        return AsyncWebhookChannelsClient(cast("SupportsAsyncAdminTransport", self))

    @property
    def schedules(self) -> AsyncSchedulesClient:
        """Return the scheduled Share exports sub-client."""
        return AsyncSchedulesClient(cast("SupportsAsyncAdminTransport", self))
