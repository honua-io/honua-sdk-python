"""Canonical scene discovery and versioned access-envelope contract models and parsers."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, TypeVar

import httpx

from honua_sdk._masked_printing import print_without_credentials
from honua_sdk._redaction import REDACTED, is_credential_name
from honua_sdk.errors import HonuaError

from ._scene_scope import (
    _ALLOWED_SCHEMES,
    _MAX_TCP_PORT,
    HonuaSceneAssetScope,
    _canonicalize_scope_prefix,
    _normalize_idna_host,
    has_sensitive_query_params,
    has_url_userinfo,
    sanitize_scene_headers,
    strip_credential_query_params,
)

if TYPE_CHECKING:
    from ._scene_access import AsyncSceneAccessSession, SceneAccessSession

_EndpointT = TypeVar("_EndpointT")

SCENE_ACCESS_ENVELOPE_CONTRACT_VERSION = "2026-08-v1"
DEFAULT_MAX_SCENE_ASSET_BYTES = 64 * 1024 * 1024
_TOKEN_PLACEHOLDER = "{token}"  # noqa: S105 -- template placeholder, not a secret
_FORBIDDEN_AFFORDANCE_KEYS = frozenset({"token", "headers", "cookie", "authorization"})


class HonuaSceneServingFormats:
    """Canonical serving-format wire values advertised by Honua Server scenes."""

    THREE_D_TILES = "3d-tiles"
    I3S = "i3s"
    COPC = "copc"
    QUANTIZED_MESH = "quantized-mesh"
    TERRAIN_RGB = "terrain-rgb"

    _SUPPORTED = frozenset({THREE_D_TILES, I3S, COPC, QUANTIZED_MESH, TERRAIN_RGB})

    @classmethod
    def is_supported(cls, value: str | None) -> bool:
        return value is not None and value.strip().lower() in cls._SUPPORTED


class HonuaSceneContentKinds:
    """Canonical semantic content-kind wire values advertised by Honua Server scenes."""

    UNCLASSIFIED = "unclassified"
    MESH = "mesh"
    BUILDINGS = "buildings"
    POINT_CLOUD = "point-cloud"
    TERRAIN = "terrain"
    VECTOR_3D = "vector-3d"

    _SUPPORTED = frozenset({UNCLASSIFIED, MESH, BUILDINGS, POINT_CLOUD, TERRAIN, VECTOR_3D})

    @classmethod
    def is_supported(cls, value: str | None) -> bool:
        return value is not None and value.strip().lower() in cls._SUPPORTED


@print_without_credentials
@dataclass(frozen=True)
class HonuaSceneAccessSessionAffordance:
    """Credential-free acquisition affordance returned by protected scene resolution."""

    href: str
    method: str

    def __post_init__(self) -> None:
        if not self.href or not self.href.strip():
            raise ValueError("Scene access-session affordance href is required.")
        if not self.method or not self.method.strip():
            raise ValueError("Scene access-session affordance method is required.")
        if has_url_userinfo(self.href):
            raise ValueError("Scene access-session affordance href must not contain user-info.")
        if has_sensitive_query_params(self.href):
            raise ValueError("Scene access-session affordance href must not contain credentials.")


@dataclass(frozen=True)
class HonuaSceneCredentialTransport:
    """Server-authored credential transport template for scoped scene assets."""

    kind: str
    name: str
    value_template: str
    preferred: bool = False


@dataclass(frozen=True)
class SceneAccessSessionOptions:
    """Configuration for acquiring a scoped scene access session."""

    transport_kind: str | None = None
    timeout: float | httpx.Timeout | None = None
    clock: Callable[[], datetime] | None = None


@print_without_credentials
@dataclass(frozen=True)
class SceneAccessFetchOptions:
    """Per-request options for scoped scene asset fetches."""

    method: str = "GET"
    headers: Mapping[str, str] | None = None
    timeout: float | httpx.Timeout | None = None
    max_redirects: int = 10
    max_response_bytes: int = DEFAULT_MAX_SCENE_ASSET_BYTES

    def __post_init__(self) -> None:
        if isinstance(self.max_response_bytes, bool) or self.max_response_bytes < 1:
            raise ValueError("max_response_bytes must be a positive integer.")


@print_without_credentials
@dataclass(frozen=True)
class SceneEndpointFetchOptions:
    """Options for fetching a resolved scene endpoint or nested asset."""

    target_uri: str | None = None
    session: "SceneAccessSession | AsyncSceneAccessSession | None" = None
    fetch_options: SceneAccessFetchOptions | None = None


class _ParsedAccessEnvelope:
    """Private runtime-only holder for a parsed access-envelope response."""

    __slots__ = (
        "_secret_token",
        "allowed_methods",
        "asset_scopes",
        "contract_version",
        "expires_at",
        "refresh_after",
        "scene_id",
        "transports",
    )

    def __init__(self, fields: Mapping[str, Any]) -> None:
        self.scene_id: str = fields["scene_id"]
        self._secret_token: str = fields["secret_token"]
        self.expires_at: datetime = fields["expires_at"]
        self.refresh_after: datetime = fields["refresh_after"]
        self.allowed_methods: tuple[str, ...] = fields["allowed_methods"]
        self.contract_version: str = fields["contract_version"]
        self.transports: tuple[HonuaSceneCredentialTransport, ...] = fields["transports"]
        self.asset_scopes: tuple[HonuaSceneAssetScope, ...] = fields["asset_scopes"]

    def __repr__(self) -> str:
        return (
            f"_ParsedAccessEnvelope(scene_id={self.scene_id!r}, "
            f"contract_version={self.contract_version!r}, token={REDACTED!r})"
        )


def _get_mapping_value(element: Any, *names: str) -> Any:
    if not isinstance(element, Mapping):
        return None
    lowered: dict[str, Any] | None = None
    for name in names:
        if name in element:
            return element[name]
        if lowered is None:
            lowered = {str(k).lower(): v for k, v in element.items()}
        candidate = lowered.get(name.lower())
        if candidate is not None:
            return candidate
    return None


def _require_non_empty_str(mapping: Mapping[str, Any], field_name: str, error_cls: type[HonuaError]) -> str:
    value = _get_mapping_value(mapping, field_name)
    if isinstance(value, str) and value.strip():
        return value.strip()
    raise error_cls(f"Scene access envelope is missing required field '{field_name}'.")


def _require_datetime(mapping: Mapping[str, Any], field_name: str, error_cls: type[HonuaError]) -> datetime:
    raw = _require_non_empty_str(mapping, field_name, error_cls)
    candidate = f"{raw[:-1]}+00:00" if raw.endswith(("Z", "z")) else raw
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError as exc:
        raise error_cls(f"Scene access envelope has invalid timestamp for '{field_name}'.") from exc
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _parse_transports(raw: Any, error_cls: type[HonuaError]) -> tuple[HonuaSceneCredentialTransport, ...]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)) or not raw:
        raise error_cls("Scene access envelope must include at least one credential transport.")
    parsed: list[HonuaSceneCredentialTransport] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        kind = _require_non_empty_str(item, "kind", error_cls).lower()
        name = _require_non_empty_str(item, "name", error_cls)
        template = _require_non_empty_str(item, "valueTemplate", error_cls)
        if kind not in ("header", "query"):
            continue
        if _TOKEN_PLACEHOLDER not in template:
            raise error_cls("Scene credential transport valueTemplate must contain '{token}'.")
        preferred_raw = _get_mapping_value(item, "preferred")
        parsed.append(
            HonuaSceneCredentialTransport(
                kind=kind,
                name=name,
                value_template=template,
                preferred=bool(preferred_raw) if isinstance(preferred_raw, bool) else False,
            )
        )
    if not parsed:
        raise error_cls("Scene access envelope has no supported credential transports.")
    return tuple(parsed)


def _parse_asset_scopes(raw: Any, error_cls: type[HonuaError]) -> tuple[HonuaSceneAssetScope, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        raise error_cls("Scene access envelope assetScopes must be a list when present.")
    scopes: list[HonuaSceneAssetScope] = []
    for item in raw:
        if not isinstance(item, Mapping):
            raise error_cls("Scene access envelope assetScopes entries must be objects.")
        scheme = _require_non_empty_str(item, "scheme", error_cls).lower()
        host = _normalize_idna_host(_require_non_empty_str(item, "host", error_cls))
        port = _get_mapping_value(item, "port")
        prefix = _require_non_empty_str(item, "pathPrefix", error_cls)
        if (
            scheme not in _ALLOWED_SCHEMES
            or host is None
            or not isinstance(port, int)
            or isinstance(port, bool)
            or not (1 <= port <= _MAX_TCP_PORT)
            or _canonicalize_scope_prefix(prefix) is None
        ):
            raise error_cls("Scene access envelope contains an invalid asset scope.")
        scopes.append(HonuaSceneAssetScope(scheme=scheme, host=host, port=port, path_prefix=prefix))
    return tuple(scopes)


def parse_access_envelope_payload(payload: Mapping[str, Any], error_cls: type[HonuaError]) -> _ParsedAccessEnvelope:
    """Validate and parse a versioned ``2026-08-v1`` scene access-envelope payload."""
    version = _require_non_empty_str(payload, "contractVersion", error_cls)
    if version != SCENE_ACCESS_ENVELOPE_CONTRACT_VERSION:
        raise error_cls(f"Unsupported scene access-envelope contractVersion {version!r}.")
    methods_raw = _get_mapping_value(payload, "allowedMethods")
    if not isinstance(methods_raw, Sequence) or isinstance(methods_raw, (str, bytes)) or not methods_raw:
        raise error_cls("Scene access envelope must specify allowedMethods.")
    methods = tuple(m.strip().upper() for m in methods_raw if isinstance(m, str) and m.strip())
    if not methods:
        raise error_cls("Scene access envelope allowedMethods must contain valid HTTP methods.")
    raw_transports = _get_mapping_value(payload, "transports", "credentialTransports")
    return _ParsedAccessEnvelope(
        {
            "scene_id": _require_non_empty_str(payload, "sceneId", error_cls),
            "secret_token": _require_non_empty_str(payload, "token", error_cls),
            "expires_at": _require_datetime(payload, "expiresAt", error_cls),
            "refresh_after": _require_datetime(payload, "refreshAfter", error_cls),
            "allowed_methods": methods,
            "contract_version": version,
            "transports": _parse_transports(raw_transports, error_cls),
            "asset_scopes": _parse_asset_scopes(_get_mapping_value(payload, "assetScopes"), error_cls),
        }
    )


def _parse_access_session_affordance(
    endpoint: Mapping[str, Any],
    error_cls: type[HonuaError],
) -> HonuaSceneAccessSessionAffordance | None:
    raw = _get_mapping_value(endpoint, "accessSession")
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise error_cls("Scene endpoint accessSession must be an object.")
    if any(str(key).lower() in _FORBIDDEN_AFFORDANCE_KEYS for key in raw):
        raise error_cls("Scene endpoint accessSession must not carry credentials.")
    href = _get_mapping_value(raw, "href")
    method = _get_mapping_value(raw, "method")
    if not isinstance(href, str) or not href.strip() or not isinstance(method, str) or not method.strip():
        raise error_cls("Scene endpoint accessSession must include explicit href and method.")
    try:
        return HonuaSceneAccessSessionAffordance(href=href.strip(), method=method.strip().upper())
    except ValueError as exc:
        raise error_cls(str(exc)) from exc


def _sanitize_discovery_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        cleaned: dict[str, Any] = {}
        for key, item in value.items():
            if is_credential_name(str(key)) and not isinstance(item, bool):
                continue
            if str(key).lower() == "headers" and isinstance(item, Mapping):
                cleaned[str(key)] = sanitize_scene_headers({str(k): str(v) for k, v in item.items()})
                continue
            cleaned[str(key)] = _sanitize_discovery_value(item)
        return cleaned
    if isinstance(value, list):
        return [_sanitize_discovery_value(item) for item in value]
    if isinstance(value, str) and has_sensitive_query_params(value):
        return strip_credential_query_params(value)
    return value


def _sanitize_discovery_raw(element: Mapping[str, Any]) -> dict[str, Any]:
    result = _sanitize_discovery_value(element)
    return dict(result) if isinstance(result, Mapping) else {}


def _select_resolution_endpoint(
    endpoints: Sequence[_EndpointT],
    *,
    kind: str | None = None,
    endpoint_format: str | None = None,
) -> _EndpointT | None:
    if kind is None and endpoint_format is None:
        return endpoints[0] if endpoints else None
    expected_kind = kind.strip().lower() if kind else None
    expected_format = endpoint_format.strip().lower() if endpoint_format else None
    for endpoint in endpoints:
        actual_format = (getattr(endpoint, "endpoint_format", None) or getattr(endpoint, "format", None) or "").lower()
        kind_ok = expected_kind is None or str(getattr(endpoint, "kind", "")).lower() == expected_kind
        format_ok = expected_format is None or actual_format == expected_format
        if kind_ok and format_ok:
            return endpoint
    return None
