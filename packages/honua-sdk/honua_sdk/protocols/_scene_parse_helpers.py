"""Low-level JSON extraction and shared scene field parsers."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from . import _scene_contracts as _sc
from . import _scene_scope as _ss
from ._scene_models import (
    HonuaSceneAccessCachePolicy,
    HonuaSceneAccessEnvelope,
    HonuaSceneAccessModes,
    HonuaSceneAuthRequirements,
    HonuaSceneBounds,
    HonuaSceneCoordinate,
    HonuaSceneEndpoint,
    HonuaSceneError,
    HonuaSceneLink,
)

_BBOX_2D_LEN = 4
_BBOX_3D_LEN = 6
_COORD_2D_LEN = 2
_COORD_3D_LEN = 3


def _get_value(element: Any, *names: str) -> Any:
    return _sc._get_mapping_value(element, *names)


def _get_str(element: Any, *names: str) -> str | None:
    value = _get_value(element, *names)
    if isinstance(value, str):
        text = value.strip()
        return text or None
    return None


def _get_bool(element: Any, *names: str) -> bool | None:
    value = _get_value(element, *names)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "1", "yes"):
            return True
        if lowered in ("false", "0", "no"):
            return False
    return None


def _get_float(element: Any, *names: str) -> float | None:
    value = _get_value(element, *names)
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        num = float(value)
        return num if math.isfinite(num) else None
    if isinstance(value, str):
        try:
            num = float(value.strip())
        except ValueError:
            return None
        return num if math.isfinite(num) else None
    return None


def _get_int(element: Any, *names: str) -> int | None:
    value = _get_value(element, *names)
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def _get_str_array(element: Any, *names: str) -> tuple[str, ...]:
    value = _get_value(element, *names)
    if isinstance(value, str):
        return tuple(part.strip() for part in value.split(",") if part.strip())
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return tuple(item.strip() for item in value if isinstance(item, str) and item.strip())
    return ()


def _parse_datetime(element: Any, *names: str) -> datetime | None:
    text = _get_str(element, *names)
    if text is None:
        return None
    candidate = text
    if candidate.endswith(("Z", "z")):
        candidate = candidate[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def _add_capability(capabilities: set[str], capability: str | None) -> None:
    if capability and capability.strip():
        capabilities.add(capability.strip())


def _parse_auth(root: Any) -> HonuaSceneAuthRequirements:
    auth_element = _get_value(root, "auth")
    auth = auth_element if isinstance(auth_element, Mapping) else root

    is_public = _get_bool(auth, "public", "isPublic")
    requires = _get_bool(auth, "requiresAuthentication", "requiresAuth", "required")
    if requires is None:
        requires = _get_bool(root, "requiresAuthentication", "requiresAuth")
    if requires is None:
        requires = (not is_public) if is_public is not None else False

    return HonuaSceneAuthRequirements(
        requires_authentication=requires,
        schemes=_get_str_array(auth, "schemes", "methods"),
        policy=_get_str(auth, "policy", "policyId"),
    )


def _normalize_access_mode(value: str) -> str:
    mode = value.strip().replace("_", "-").lower()
    return {
        "signedurl": HonuaSceneAccessModes.SIGNED_URL,
        "signed-url": HonuaSceneAccessModes.SIGNED_URL,
        "header": HonuaSceneAccessModes.HEADERS,
        "headers": HonuaSceneAccessModes.HEADERS,
        "proxy": HonuaSceneAccessModes.PROXY,
        "public": HonuaSceneAccessModes.PUBLIC,
    }.get(mode, value.strip().replace("_", "-"))


def _parse_access_cache_policy(access: Any) -> HonuaSceneAccessCachePolicy:
    cache = _get_value(access, "cache")
    if not isinstance(cache, Mapping):
        return HonuaSceneAccessCachePolicy()
    return HonuaSceneAccessCachePolicy(
        public=_get_bool(cache, "public", "shared"),
        max_age_seconds=_get_int(cache, "maxAgeSeconds", "maxAge"),
        stale_while_revalidate_seconds=_get_int(cache, "staleWhileRevalidateSeconds", "staleWhileRevalidate"),
        no_store=_get_bool(cache, "noStore", "no-store") or False,
    )


def _parse_access_envelope(root: Any) -> HonuaSceneAccessEnvelope | None:
    access_element = _get_value(root, "access")
    has_access_object = isinstance(access_element, Mapping)
    access = access_element if has_access_object else root

    if has_access_object:
        raw_mode = _get_str(access, "mode", "accessMode", "type")
    else:
        raw_mode = _get_str(access, "mode", "accessMode") or _get_str(root, "accessMode")

    if not raw_mode and not has_access_object:
        return None

    mode = _normalize_access_mode(raw_mode or "unknown")
    expires_at = _parse_datetime(access, "expiresAtUtc", "expiresAt", "expiration", "validUntil")
    if expires_at is None and has_access_object:
        expires_at = _parse_datetime(root, "expiresAt", "expiration", "validUntil")

    custom_headers = _get_bool(access, "customHeadersAllowed", "headersAllowed", "allowCustomHeaders")
    if custom_headers is None:
        custom_headers = mode.lower() == HonuaSceneAccessModes.HEADERS

    return HonuaSceneAccessEnvelope(
        mode=mode,
        refresh_after=_parse_datetime(access, "refreshAfterUtc", "refreshAfter", "refreshAt"),
        expires_at=expires_at,
        cors_mode=_get_str(access, "corsMode", "cors"),
        cache=_parse_access_cache_policy(access),
        custom_headers_allowed=custom_headers,
        revocation_key=_get_str(access, "revocationKey", "revision", "serverRevision"),
    )


def _parse_headers(endpoint: Any) -> dict[str, str]:
    headers = _get_value(endpoint, "headers")
    if not isinstance(headers, Mapping):
        return {}
    return _ss.sanitize_scene_headers({str(k): v for k, v in headers.items() if isinstance(v, str)})


def _parse_capabilities(root: Any, endpoints: Sequence[HonuaSceneEndpoint]) -> tuple[str, ...]:
    capabilities: set[str] = set()
    value = _get_value(root, "capabilities")
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        for item in value:
            if isinstance(item, str):
                _add_capability(capabilities, item)
    elif isinstance(value, Mapping):
        for name, flag in value.items():
            if flag is not False:
                _add_capability(capabilities, str(name))
    elif isinstance(value, str):
        for capability in value.split(","):
            _add_capability(capabilities, capability)

    for endpoint in endpoints:
        _add_capability(capabilities, endpoint.kind)
        _add_capability(capabilities, endpoint.format)

    return tuple(sorted(capabilities, key=str.lower))


def _parse_attribution(root: Any) -> tuple[str, ...]:
    for property_name in ("attribution", "attributions"):
        value = _get_value(root, property_name)
        if isinstance(value, str):
            text = value.strip()
            return (text,) if text else ()
        if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
            return tuple(item.strip() for item in value if isinstance(item, str) and item.strip())
    return ()


def _parse_bounds(root: Any) -> HonuaSceneBounds | None:
    bounds = _get_value(root, "bounds")
    if isinstance(bounds, Mapping):
        min_lon = _get_float(bounds, "minLongitude", "west", "xmin")
        min_lat = _get_float(bounds, "minLatitude", "south", "ymin")
        max_lon = _get_float(bounds, "maxLongitude", "east", "xmax")
        max_lat = _get_float(bounds, "maxLatitude", "north", "ymax")
        if min_lon is not None and min_lat is not None and max_lon is not None and max_lat is not None:
            return HonuaSceneBounds(
                min_longitude=min_lon,
                min_latitude=min_lat,
                max_longitude=max_lon,
                max_latitude=max_lat,
                min_height=_get_float(bounds, "minHeight", "zmin"),
                max_height=_get_float(bounds, "maxHeight", "zmax"),
            )

    bbox = _get_value(root, "bbox")
    if not isinstance(bbox, Sequence) or isinstance(bbox, (str, bytes)):
        return None
    values: list[float] = []
    for item in bbox:
        if not isinstance(item, (int, float)) or isinstance(item, bool) or not math.isfinite(item):
            return None
        values.append(float(item))
    if len(values) >= _BBOX_3D_LEN:
        return HonuaSceneBounds(
            min_longitude=values[0],
            min_latitude=values[1],
            min_height=values[2],
            max_longitude=values[3],
            max_latitude=values[4],
            max_height=values[5],
        )
    if len(values) >= _BBOX_2D_LEN:
        return HonuaSceneBounds(
            min_longitude=values[0],
            min_latitude=values[1],
            max_longitude=values[2],
            max_latitude=values[3],
        )
    return None


def _parse_coordinate(root: Any, property_name: str) -> HonuaSceneCoordinate | None:
    coordinate = _get_value(root, property_name)
    if isinstance(coordinate, Mapping):
        latitude = _get_float(coordinate, "latitude", "lat", "y")
        longitude = _get_float(coordinate, "longitude", "lon", "lng", "x")
        if latitude is not None and longitude is not None:
            return HonuaSceneCoordinate(
                latitude=latitude,
                longitude=longitude,
                height=_get_float(coordinate, "height", "z"),
            )
    if isinstance(coordinate, Sequence) and not isinstance(coordinate, (str, bytes)):
        values: list[float] = []
        for item in coordinate:
            if not isinstance(item, (int, float)) or isinstance(item, bool) or not math.isfinite(item):
                return None
            values.append(float(item))
        if len(values) >= _COORD_2D_LEN:
            return HonuaSceneCoordinate(
                longitude=values[0],
                latitude=values[1],
                height=values[2] if len(values) >= _COORD_3D_LEN else None,
            )
    return None


def _parse_links(root: Any) -> tuple[HonuaSceneLink, ...]:
    links = _get_value(root, "links")
    if not isinstance(links, Sequence) or isinstance(links, (str, bytes)):
        return ()
    result: list[HonuaSceneLink] = []
    for link in links:
        if not isinstance(link, Mapping):
            continue
        href = _get_str(link, "href", "url")
        if href is None:
            raise HonuaSceneError("Scene link is missing an href.")
        result.append(
            HonuaSceneLink(
                rel=_get_str(link, "rel") or "related",
                href=href,
                type=_get_str(link, "type", "mediaType"),
                title=_get_str(link, "title"),
            )
        )
    return tuple(result)


def _enumerate_scene_items(root: Any) -> list[Mapping[str, Any]]:
    if isinstance(root, Sequence) and not isinstance(root, (str, bytes)):
        return [item for item in root if isinstance(item, Mapping)]
    for property_name in ("scenes", "items", "features"):
        items = _get_value(root, property_name)
        if isinstance(items, Sequence) and not isinstance(items, (str, bytes)):
            return [item for item in items if isinstance(item, Mapping)]
    raise HonuaSceneError("Scene list response must contain a scenes array.")
