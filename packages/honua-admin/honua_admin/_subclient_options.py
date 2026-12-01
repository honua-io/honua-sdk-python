"""Shared TypedDict option bags for Honua Admin resource sub-clients."""

from __future__ import annotations

from collections.abc import Mapping
from types import EllipsisType
from typing import Any, Required, TypedDict

import httpx

from ._models import StyleEncoding


class AdminCallOptions(TypedDict, total=False):
    """Per-call HTTP options for read-only admin sub-client methods."""

    timeout: float | httpx.Timeout | None
    extra_headers: Mapping[str, str] | None


class AdminWriteOptions(AdminCallOptions, total=False):
    """Per-call HTTP options for mutating admin sub-client methods."""

    idempotency_key: str | None


class AccessPolicyUpdateOptions(AdminWriteOptions, total=False):
    """Options for :meth:`AdminServicesClient.update_access_policy`."""

    allow_anonymous: bool | None
    allow_anonymous_write: bool | None
    allowed_roles: list[str] | None
    allowed_write_roles: list[str] | None


class MapServerSettingsUpdateOptions(AdminWriteOptions, total=False):
    """Options for :meth:`AdminServicesClient.update_mapserver_settings`."""

    max_image_width: int | None
    max_image_height: int | None
    default_image_width: int | None
    default_image_height: int | None
    default_dpi: int | None
    default_format: str | None
    default_transparent: bool | None
    max_features_per_layer: int | None
    extra_settings: Mapping[str, Any] | None


class FolderCallOptions(AdminCallOptions, total=False):
    """Options for catalog folder operations."""

    namespace: str | None


class FolderMoveOptions(FolderCallOptions, total=False):
    """Options for moving a service into a catalog folder."""

    if_match: Required[str]


class FolderCreateOptions(FolderCallOptions, total=False):
    """Options for :meth:`AdminFoldersClient.create`."""

    title: str | None


class FolderUpdateOptions(FolderCallOptions, total=False):
    """Options for :meth:`AdminFoldersClient.update`."""

    name: str | None
    title: str | EllipsisType | None


class LayerListOptions(AdminCallOptions, total=False):
    """Options for :meth:`AdminLayersClient.list`."""

    service_name: str | None


class LayerToggleOptions(AdminWriteOptions, total=False):
    """Options for enabling or disabling published layers."""

    service_name: str | None


class StylesheetOptions(AdminCallOptions, total=False):
    """Options for :meth:`AdminStylesClient.get_stylesheet`."""

    encoding: StyleEncoding


class StyleUpdateOptions(AdminWriteOptions, total=False):
    """Options for :meth:`AdminStylesClient.update`."""

    strict: bool


class ProposalListOptions(AdminCallOptions, total=False):
    """Filter and HTTP options for :meth:`AdminProposalsClient.list`."""

    status: str | None
    kind: str | None
    requested_by: str | None
