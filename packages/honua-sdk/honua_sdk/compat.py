"""Protocol compatibility clients and helpers (GeoServices Portal facade)."""

from __future__ import annotations

from ._portal_models import (
    PortalAuthInfo,
    PortalClientConfig,
    PortalFeatureServiceRef,
    PortalInfo,
    PortalItem,
    PortalRequestOptions,
    PortalSearchOptions,
    PortalSearchResult,
    PortalSelf,
    PortalTokenCredential,
    PortalTokenOptions,
    PortalUser,
)
from ._portal_urls import normalize_portal_url, resolve_feature_service_url
from .async_portal import AsyncHonuaPortalClient, AsyncPortalFeatureService
from .portal import HonuaPortalClient, PortalFeatureService

__all__ = [
    "AsyncHonuaPortalClient",
    "AsyncPortalFeatureService",
    "HonuaPortalClient",
    "PortalAuthInfo",
    "PortalClientConfig",
    "PortalFeatureService",
    "PortalFeatureServiceRef",
    "PortalInfo",
    "PortalItem",
    "PortalRequestOptions",
    "PortalSearchOptions",
    "PortalSearchResult",
    "PortalSelf",
    "PortalTokenCredential",
    "PortalTokenOptions",
    "PortalUser",
    "normalize_portal_url",
    "resolve_feature_service_url",
]
