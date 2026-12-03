"""operations sub-clients (connections, styles, proposals) and mixin."""
# AUTO-GENERATED from packages/honua-admin/honua_admin/_subclients_ops_async.py
# by scripts/gen_sync.py — do not edit by hand.
# Edit the async source-of-truth and run `python scripts/gen_sync.py`.

from __future__ import annotations

from ._subclient_connections import AdminConnectionsClient
from ._subclient_proposals import AdminProposalsClient
from ._subclient_styles import AdminStylesClient
from ._subclients_catalog_sync import (
    AdminFoldersClient,
    AdminLayersClient,
    AdminServicesClient,
)
from ._transport import SupportsSyncAdminLayerTransport, SupportsSyncAdminTransport
from .alerts import AlertsClient
from .schedules import SchedulesClient
from .webhooks import WebhookChannelsClient

__all__ = [
    "AdminConnectionsClient",
    "AdminProposalsClient",
    "AdminStylesClient",
    "AdminSubclientsMixin",
    "AlertsClient",
    "SchedulesClient",
    "WebhookChannelsClient",
]


class AdminSubclientsMixin:
    """Resource-scoped sub-client properties mixed into :class:`HonuaAdminClient`."""

    @property
    def services(self: SupportsSyncAdminTransport) -> AdminServicesClient:
        """Return the service-management sub-client."""
        return AdminServicesClient(self)

    @property
    def layers(self: SupportsSyncAdminLayerTransport) -> AdminLayersClient:
        """Return the layer-publishing and styling sub-client."""
        return AdminLayersClient(self)

    @property
    def connections(self: SupportsSyncAdminTransport) -> AdminConnectionsClient:
        """Return the secure-connections sub-client."""
        return AdminConnectionsClient(self)

    @property
    def folders(self: SupportsSyncAdminTransport) -> AdminFoldersClient:
        """Return the catalog-folders sub-client."""
        return AdminFoldersClient(self)

    @property
    def styles(self: SupportsSyncAdminTransport) -> AdminStylesClient:
        """Return the OGC and layer-styles sub-client."""
        return AdminStylesClient(self)

    @property
    def proposals(self: SupportsSyncAdminTransport) -> AdminProposalsClient:
        """Return the operation-proposals sub-client."""
        return AdminProposalsClient(self)

    @property
    def alerts(self: SupportsSyncAdminTransport) -> AlertsClient:
        """Return the alert zones, rules, and incident-lifecycle sub-client."""
        return AlertsClient(self)

    @property
    def webhooks(self: SupportsSyncAdminTransport) -> WebhookChannelsClient:
        """Return the alert webhook and notification channels sub-client."""
        return WebhookChannelsClient(self)

    @property
    def schedules(self: SupportsSyncAdminTransport) -> SchedulesClient:
        """Return the scheduled Share exports sub-client."""
        return SchedulesClient(self)
