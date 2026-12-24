"""Pure data models and option types for the Honua Portal ``/sharing/rest`` facade."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx

from ._masked_printing import print_without_credentials
from ._page_walk import Continuation, PageReading, row_key_set
from .auth import AuthProvider, BearerToken
from .errors import HonuaError
from .models import ServiceAddress

_EXTENT_PAIR_LEN = 2


def _opt_str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _int_value(value: Any, default: int = 0) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else default


def _opt_int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _str_tuple(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list | tuple):
        return ()
    return tuple(item for item in value if isinstance(item, str))


def _is_coord_pair(pair: Any) -> bool:
    if not isinstance(pair, list | tuple) or len(pair) != _EXTENT_PAIR_LEN:
        return False
    return all(isinstance(coord, int | float) and not isinstance(coord, bool) for coord in pair)


def _parse_extent(value: Any) -> tuple[tuple[float, float], tuple[float, float]] | None:
    if not isinstance(value, list | tuple) or len(value) != _EXTENT_PAIR_LEN:
        return None
    low, high = value
    if not (_is_coord_pair(low) and _is_coord_pair(high)):
        return None
    return ((float(low[0]), float(low[1])), (float(high[0]), float(high[1])))


@print_without_credentials
@dataclass(frozen=True)
class PortalAuthInfo:
    """Authentication metadata block returned by ``/sharing/rest/info``."""

    is_token_based_security: bool = False
    token_services_url: "str | None" = None
    raw: "Mapping[str, Any]" = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "PortalAuthInfo":
        return cls(
            is_token_based_security=bool(payload.get("isTokenBasedSecurity", False)),
            token_services_url=_opt_str(payload.get("tokenServicesUrl")),
            raw=dict(payload),
        )


@print_without_credentials
@dataclass(frozen=True)
class PortalInfo:
    """Parsed ``GET /sharing/rest/info`` discovery document."""

    owning_system_url: "str | None" = None
    auth_info: "PortalAuthInfo | None" = None
    raw: "Mapping[str, Any]" = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "PortalInfo":
        raw_auth = payload.get("authInfo")
        auth_info = PortalAuthInfo.from_dict(raw_auth) if isinstance(raw_auth, Mapping) else None
        return cls(
            owning_system_url=_opt_str(payload.get("owningSystemUrl")),
            auth_info=auth_info,
            raw=dict(payload),
        )


@print_without_credentials
@dataclass(frozen=True)
class PortalUser:
    """Authenticated user block returned by ``/sharing/rest/portals/self``."""

    username: str
    full_name: "str | None" = None
    role: "str | None" = None
    raw: "Mapping[str, Any]" = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "PortalUser":
        username = payload.get("username")
        return cls(
            username=str(username) if username is not None else "",
            full_name=_opt_str(payload.get("fullName")),
            role=_opt_str(payload.get("role")),
            raw=dict(payload),
        )


@print_without_credentials
@dataclass(frozen=True)
class PortalSelf:
    """Parsed ``GET /sharing/rest/portals/self`` response."""

    id: "str | None" = None
    is_portal: bool = True
    name: "str | None" = None
    portal_name: "str | None" = None
    user: "PortalUser | None" = None
    helper_services: "Mapping[str, Any]" = field(default_factory=dict)
    raw: "Mapping[str, Any]" = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "PortalSelf":
        raw_user = payload.get("user")
        user = PortalUser.from_dict(raw_user) if isinstance(raw_user, Mapping) else None
        raw_helpers = payload.get("helperServices")
        helpers = dict(raw_helpers) if isinstance(raw_helpers, Mapping) else {}
        return cls(
            id=_opt_str(payload.get("id")),
            is_portal=bool(payload.get("isPortal", True)),
            name=_opt_str(payload.get("name")),
            portal_name=_opt_str(payload.get("portalName")),
            user=user,
            helper_services=helpers,
            raw=dict(payload),
        )


@dataclass(frozen=True)
class PortalTokenCredential:
    """Token credential returned by ``POST /sharing/rest/generateToken``.

    ``expires`` preserves the server contract as Unix **milliseconds**.
    """

    token: str = field(repr=False)
    expires: int
    ssl: bool = True
    raw: "Mapping[str, Any]" = field(default_factory=dict, repr=False)

    @property
    def expires_at_ms(self) -> int:
        """Absolute expiry timestamp in Unix milliseconds."""
        return self.expires

    @property
    def expires_at(self) -> datetime:
        """Absolute expiry converted from Unix milliseconds to UTC ``datetime``."""
        return datetime.fromtimestamp(self.expires / 1000.0, tz=UTC)

    def to_bearer_token(self) -> BearerToken:
        """Convert this credential into an SDK :class:`BearerToken`."""
        return BearerToken(access_token=self.token, expires_at=self.expires_at)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "PortalTokenCredential":
        token = payload.get("token")
        if not isinstance(token, str) or not token:
            raise HonuaError("Portal generateToken response did not include a non-empty token.")
        expires = _opt_int(payload.get("expires"))
        if expires is None or expires < 0:
            raise HonuaError("Portal generateToken response did not include a valid Unix-millisecond expires value.")
        return cls(
            token=token,
            expires=expires,
            ssl=bool(payload.get("ssl", True)),
            raw=dict(payload),
        )


@print_without_credentials
@dataclass(frozen=True)
class PortalItem:
    """Single item returned by ``/sharing/rest/search`` or ``/sharing/rest/content/items/{id}``."""

    id: str
    title: str = ""
    type: str = ""
    owner: str = ""
    access: str = ""
    url: "str | None" = None
    snippet: "str | None" = None
    description: "str | None" = None
    created: "int | None" = None
    modified: "int | None" = None
    type_keywords: "tuple[str, ...]" = ()
    tags: "tuple[str, ...]" = ()
    extent: "tuple[tuple[float, float], tuple[float, float]] | None" = None
    spatial_reference: "str | Mapping[str, Any] | None" = None
    culture: "str | None" = None
    num_comments: int = 0
    num_views: int = 0
    raw: "Mapping[str, Any]" = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "PortalItem":
        raw_sr = payload.get("spatialReference")
        spatial_ref: str | Mapping[str, Any] | None
        if isinstance(raw_sr, Mapping):
            spatial_ref = dict(raw_sr)
        elif isinstance(raw_sr, str) and raw_sr:
            spatial_ref = raw_sr
        else:
            spatial_ref = None
        return cls(
            id=str(payload.get("id", "")),
            title=str(payload.get("title", "")),
            type=str(payload.get("type", "")),
            owner=str(payload.get("owner", "")),
            access=str(payload.get("access", "")),
            url=_opt_str(payload.get("url")),
            snippet=_opt_str(payload.get("snippet")),
            description=_opt_str(payload.get("description")),
            created=_opt_int(payload.get("created")),
            modified=_opt_int(payload.get("modified")),
            type_keywords=_str_tuple(payload.get("typeKeywords")),
            tags=_str_tuple(payload.get("tags")),
            extent=_parse_extent(payload.get("extent")),
            spatial_reference=spatial_ref,
            culture=_opt_str(payload.get("culture")),
            num_comments=_int_value(payload.get("numComments")),
            num_views=_int_value(payload.get("numViews")),
            raw=dict(payload),
        )


@print_without_credentials
@dataclass(frozen=True)
class PortalSearchResult:
    """Single page returned by ``GET /sharing/rest/search``."""

    query: str = ""
    total: int = 0
    start: int = 1
    num: int = 0
    next_start: int = -1
    results: "tuple[PortalItem, ...]" = ()
    raw: "Mapping[str, Any]" = field(default_factory=dict)

    @property
    def has_next(self) -> bool:
        """Whether ``next_start`` advertises a subsequent page (``nextStart > 0``)."""
        return self.next_start > 0

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "PortalSearchResult":
        raw_results = payload.get("results")
        items: Sequence[PortalItem] = (
            tuple(PortalItem.from_dict(entry) for entry in raw_results if isinstance(entry, Mapping))
            if isinstance(raw_results, list)
            else ()
        )
        return cls(
            query=str(payload.get("query", "")),
            total=_int_value(payload.get("total")),
            start=_int_value(payload.get("start"), default=1),
            num=_int_value(payload.get("num"), default=len(items)),
            next_start=_int_value(payload.get("nextStart"), default=-1),
            results=tuple(items),
            raw=dict(payload),
        )


def search_page_reading(page: PortalSearchResult) -> PageReading[PortalSearchResult]:
    """Read where the next page of a search starts; ``-1`` says that there is none."""
    return PageReading(
        page=page,
        row_count=len(page.results),
        row_keys=row_key_set(item.id for item in page.results),
        total=page.total if "total" in page.raw else None,
        more=False if "nextStart" in page.raw else None,
        continuation=Continuation(page.next_start, page.next_start) if page.has_next else None,
    )


@print_without_credentials
@dataclass(frozen=True)
class PortalFeatureServiceRef:
    """Parsed GeoServices FeatureServer target resolved from a Portal item URL."""

    base_url: str
    service_id: str
    service_url: str
    service_address: ServiceAddress
    layer_id: "int | None" = None


@print_without_credentials
@dataclass(frozen=True)
class PortalRequestOptions:
    """Per-call overrides for Portal facade requests."""

    token: "str | None" = field(default=None, repr=False)
    timeout: "float | httpx.Timeout | None" = None
    extra_headers: "Mapping[str, str] | None" = None


@print_without_credentials
@dataclass(frozen=True)
class PortalTokenOptions:
    """Optional parameters for ``generate_token``."""

    client: "str | None" = None
    referer: "str | None" = None
    expiration_minutes: "int | None" = None
    timeout: "float | httpx.Timeout | None" = None
    extra_headers: "Mapping[str, str] | None" = None


@print_without_credentials
@dataclass(frozen=True)
class PortalSearchOptions:
    """Structured query and paging options for ``search`` / ``search_pages`` / ``search_all``."""

    q: str = ""
    start: int = 1
    num: int = 25
    sort_field: "str | None" = None
    sort_order: "str | None" = None
    token: "str | None" = field(default=None, repr=False)
    timeout: "float | httpx.Timeout | None" = None
    extra_headers: "Mapping[str, str] | None" = None


@print_without_credentials
@dataclass(frozen=True)
class PortalClientConfig:
    """Optional HTTP transport, retry, and fallback auth configuration for Portal clients."""

    timeout: float = 30.0
    api_key: "str | None" = field(default=None, repr=False)
    auth_provider: "AuthProvider | None" = None
    follow_redirects: bool = False
    client: "httpx.Client | httpx.AsyncClient | None" = None
    transport: "httpx.BaseTransport | httpx.AsyncBaseTransport | None" = None
    max_retries: int = 3
    allow_insecure_http: bool = False


__all__ = [
    "PortalAuthInfo",
    "PortalClientConfig",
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
]
