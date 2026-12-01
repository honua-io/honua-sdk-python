"""catalog sub-clients (services, layers, folders) for Honua Admin."""
# AUTO-GENERATED from packages/honua-admin/honua_admin/_subclients_catalog_async.py
# by scripts/gen_sync.py — do not edit by hand.
# Edit the async source-of-truth and run `python scripts/gen_sync.py`.

from __future__ import annotations

from ._subclient_folders import AdminFoldersClient
from ._subclient_layers import AdminLayersClient
from ._subclient_services import AdminServicesClient

__all__ = [
    "AdminFoldersClient",
    "AdminLayersClient",
    "AdminServicesClient",
]
