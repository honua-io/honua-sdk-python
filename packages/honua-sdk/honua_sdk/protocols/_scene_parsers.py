"""Scene metadata, resolution, and elevation JSON parsers."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from . import _scene_contracts as _sc
from . import _scene_scope as _ss
from ._scene_models import (
    ElevationProfile,
    ElevationProfileSample,
    ElevationSourceMetadata,
    ElevationValue,
    HonuaSceneAccessEnvelope,
    HonuaSceneCapabilities,
    HonuaSceneEndpoint,
    HonuaSceneError,
    HonuaSceneMetadata,
    HonuaSceneResolution,
    HonuaSceneSummary,
)
from ._scene_parse_helpers import (
    _get_bool,
    _get_float,
    _get_int,
    _get_str,
    _get_value,
    _parse_access_envelope,
    _parse_attribution,
    _parse_auth,
    _parse_bounds,
    _parse_capabilities,
    _parse_coordinate,
    _parse_datetime,
    _parse_headers,
    _parse_links,
)


@dataclass(frozen=True)
class _EndpointDefaults:
    kind: str
    requires_auth: bool
    access: HonuaSceneAccessEnvelope | None


@dataclass(frozen=True)
class _EndpointSpec:
    default_kind: str
    object_property: str
    url_property: str


_TILESET_SPEC = _EndpointSpec(HonuaSceneCapabilities.THREE_D_TILES, "tileset", "tilesetUrl")
_TERRAIN_SPEC = _EndpointSpec(HonuaSceneCapabilities.TERRAIN, "terrain", "terrainUrl")


def _parse_endpoint_object(
    endpoint: Mapping[str, Any],
    defaults: _EndpointDefaults,
) -> HonuaSceneEndpoint:
    url = _get_str(endpoint, "url", "href")
    if url is None:
        raise HonuaSceneError(f"Scene endpoint '{defaults.kind}' is missing a url.")
    access_session = _sc._parse_access_session_affordance(endpoint, HonuaSceneError)
    if access_session is not None and (_ss.has_url_userinfo(url) or _ss.has_sensitive_query_params(url)):
        raise HonuaSceneError("Protected scene endpoint URL must not carry credentials or user-info.")
    access = _parse_access_envelope(endpoint) or defaults.access
    requires_auth = _get_bool(endpoint, "requiresAuthentication", "requiresAuth")
    endpoint_format = _get_str(endpoint, "endpointFormat") or _get_str(endpoint, "format")
    return HonuaSceneEndpoint(
        kind=_get_str(endpoint, "kind", "type") or defaults.kind,
        url=url,
        media_type=_get_str(endpoint, "mediaType", "contentType"),
        format=_get_str(endpoint, "format") or endpoint_format or defaults.kind,
        requires_authentication=requires_auth if requires_auth is not None else defaults.requires_auth,
        headers=_parse_headers(endpoint),
        access=access,
        endpoint_format=endpoint_format,
        access_session=access_session,
    )


def _parse_endpoint(
    root: Any,
    spec: _EndpointSpec,
    inherited_access: HonuaSceneAccessEnvelope | None,
) -> HonuaSceneEndpoint | None:
    inherited_requires_auth = _parse_auth(root).requires_authentication
    defaults = _EndpointDefaults(spec.default_kind, inherited_requires_auth, inherited_access)

    endpoint = _get_value(root, spec.object_property)
    if isinstance(endpoint, Mapping):
        return _parse_endpoint_object(endpoint, defaults)

    endpoints = _get_value(root, "endpoints")
    if isinstance(endpoints, Mapping):
        nested = _get_value(endpoints, spec.object_property)
        if isinstance(nested, Mapping):
            return _parse_endpoint_object(nested, defaults)

    url = _get_str(root, spec.url_property)
    if url is None:
        return None
    return HonuaSceneEndpoint(
        kind=spec.default_kind,
        url=url,
        media_type="application/json" if spec.default_kind == HonuaSceneCapabilities.THREE_D_TILES else None,
        format=spec.default_kind,
        requires_authentication=inherited_requires_auth,
        access=inherited_access,
    )


def _parse_endpoint_array(
    root: Any,
    inherited_access: HonuaSceneAccessEnvelope | None,
) -> list[HonuaSceneEndpoint]:
    endpoints = _get_value(root, "endpoints")
    if not isinstance(endpoints, Sequence) or isinstance(endpoints, (str, bytes)):
        return []
    inherited_requires_auth = _parse_auth(root).requires_authentication
    result: list[HonuaSceneEndpoint] = []
    for endpoint in endpoints:
        if isinstance(endpoint, Mapping):
            kind = _get_str(endpoint, "kind", "type") or "resource"
            defaults = _EndpointDefaults(kind, inherited_requires_auth, inherited_access)
            result.append(_parse_endpoint_object(endpoint, defaults))
    return result


def parse_scene_summary(element: Mapping[str, Any]) -> HonuaSceneSummary:
    scene_id = _get_str(element, "id", "sceneId")
    if scene_id is None:
        raise HonuaSceneError("Scene item is missing an id.")
    access = _parse_access_envelope(element)
    tileset = _parse_endpoint(element, _TILESET_SPEC, access)
    terrain = _parse_endpoint(element, _TERRAIN_SPEC, access)
    endpoints = [endpoint for endpoint in (tileset, terrain) if endpoint is not None]
    return HonuaSceneSummary(
        id=scene_id,
        name=_get_str(element, "name", "title") or scene_id,
        description=_get_str(element, "description"),
        bounds=_parse_bounds(element),
        capabilities=_parse_capabilities(element, endpoints),
        attribution=_parse_attribution(element),
        auth=_parse_auth(element),
        updated_at=_parse_datetime(element, "updatedAt", "modifiedAt", "lastModified"),
        raw_response=_sc._sanitize_discovery_raw(element),
        serving_format=_get_str(element, "servingFormat"),
        content_kind=_get_str(element, "contentKind"),
    )


def parse_scene_metadata(element: Mapping[str, Any]) -> HonuaSceneMetadata:
    scene_id = _get_str(element, "id", "sceneId")
    if scene_id is None:
        raise HonuaSceneError("Scene metadata is missing an id.")
    access = _parse_access_envelope(element)
    tileset = _parse_endpoint(element, _TILESET_SPEC, access)
    terrain = _parse_endpoint(element, _TERRAIN_SPEC, access)
    endpoints = [endpoint for endpoint in (tileset, terrain) if endpoint is not None]
    return HonuaSceneMetadata(
        id=scene_id,
        name=_get_str(element, "name", "title") or scene_id,
        description=_get_str(element, "description"),
        tileset=tileset,
        terrain=terrain,
        center=_parse_coordinate(element, "center"),
        bounds=_parse_bounds(element),
        capabilities=_parse_capabilities(element, endpoints),
        attribution=_parse_attribution(element),
        auth=_parse_auth(element),
        links=_parse_links(element),
        updated_at=_parse_datetime(element, "updatedAt", "modifiedAt", "lastModified"),
        raw_response=_sc._sanitize_discovery_raw(element),
        serving_format=_get_str(element, "servingFormat"),
        content_kind=_get_str(element, "contentKind"),
    )


def _find_endpoint_url(endpoints: Sequence[HonuaSceneEndpoint], kind: str) -> str | None:
    for endpoint in endpoints:
        if endpoint.kind.lower() == kind.lower() or (endpoint.format or "").lower() == kind.lower():
            return endpoint.url
    return None


def parse_scene_resolution(root: Mapping[str, Any], fallback_scene_id: str) -> HonuaSceneResolution:
    scene_id = _get_str(root, "sceneId", "id") or fallback_scene_id
    access = _parse_access_envelope(root)
    tileset = _parse_endpoint(root, _TILESET_SPEC, access)
    terrain = _parse_endpoint(root, _TERRAIN_SPEC, access)

    endpoints: list[HonuaSceneEndpoint] = list(_parse_endpoint_array(root, access))
    for endpoint in (tileset, terrain):
        if endpoint is not None:
            endpoints.append(endpoint)
    seen: set[tuple[str, str]] = set()
    deduped: list[HonuaSceneEndpoint] = []
    for endpoint in endpoints:
        key = (endpoint.kind, endpoint.url)
        if key not in seen:
            seen.add(key)
            deduped.append(endpoint)

    capabilities = _parse_capabilities(root, deduped)
    return HonuaSceneResolution(
        scene_id=scene_id,
        tileset_url=_find_endpoint_url(deduped, HonuaSceneCapabilities.THREE_D_TILES)
        or (tileset.url if tileset else None)
        or _get_str(root, "tilesetUrl"),
        terrain_url=_find_endpoint_url(deduped, HonuaSceneCapabilities.TERRAIN)
        or (terrain.url if terrain else None)
        or _get_str(root, "terrainUrl"),
        endpoints=tuple(deduped),
        capabilities=capabilities,
        auth=_parse_auth(root),
        expires_at=_parse_datetime(root, "expiresAt", "expiration", "validUntil")
        or (access.expires_at if access is not None else None),
        access=access,
        raw_response=_sc._sanitize_discovery_raw(root),
        serving_format=_get_str(root, "servingFormat"),
        content_kind=_get_str(root, "contentKind"),
    )


def _ensure_capabilities(
    scene_id: str,
    available: Sequence[str],
    required: Sequence[str] | None,
) -> None:
    if not required:
        return
    available_lower = {item.lower() for item in available}
    missing = [item for item in required if item and item.lower() not in available_lower]
    if missing:
        raise HonuaSceneError(
            f"Scene '{scene_id}' does not expose required capability: {', '.join(missing)}."
        )


def _parse_elevation_source(root: Any) -> ElevationSourceMetadata:
    source = _get_value(root, "source")
    if not isinstance(source, Mapping):
        return ElevationSourceMetadata()
    raster_ids_raw = _get_value(source, "rasterIds")
    raster_ids: tuple[int, ...] = ()
    if isinstance(raster_ids_raw, Sequence) and not isinstance(raster_ids_raw, (str, bytes)):
        raster_ids = tuple(
            int(item) for item in raster_ids_raw if isinstance(item, (int, float)) and not isinstance(item, bool)
        )
    return ElevationSourceMetadata(
        raster_ids=raster_ids,
        raster_count=_get_int(source, "rasterCount") or 0,
        source_srid=_get_int(source, "sourceSrid"),
        source_crs=_get_str(source, "sourceCrs"),
        pixel_type=_get_str(source, "pixelType"),
        no_data_value=_get_float(source, "noDataValue"),
        vertical_unit=_get_str(source, "verticalUnit"),
        vertical_datum=_get_str(source, "verticalDatum"),
        vertical_unit_assumption=_get_str(source, "verticalUnitAssumption"),
        band=_get_int(source, "band") or 1,
        raw_response=dict(source),
    )


def parse_elevation_value(root: Mapping[str, Any]) -> ElevationValue:
    dataset_id = _get_str(root, "datasetId")
    if dataset_id is None:
        raise HonuaSceneError("Elevation value response is missing datasetId.")
    layer_id = _get_int(root, "layerId")
    return ElevationValue(
        dataset_id=dataset_id,
        layer_id=layer_id if layer_id is not None else 0,
        elevation=_get_float(root, "elevation"),
        no_data=_get_bool(root, "noData") or False,
        out_of_bounds=_get_bool(root, "outOfBounds") or False,
        x=_get_float(root, "x") or 0.0,
        y=_get_float(root, "y") or 0.0,
        query_srid=_get_int(root, "querySrid"),
        mosaic_rule=_get_str(root, "mosaicRule") or "",
        source=_parse_elevation_source(root),
        raw_response=dict(root),
    )


def parse_elevation_profile(root: Mapping[str, Any]) -> ElevationProfile:
    dataset_id = _get_str(root, "datasetId")
    if dataset_id is None:
        raise HonuaSceneError("Elevation profile response is missing datasetId.")
    samples_raw = _get_value(root, "samples")
    samples: list[ElevationProfileSample] = []
    if isinstance(samples_raw, Sequence) and not isinstance(samples_raw, (str, bytes)):
        for sample in samples_raw:
            if not isinstance(sample, Mapping):
                continue
            samples.append(
                ElevationProfileSample(
                    distance_meters=_get_float(sample, "distanceMeters") or 0.0,
                    elevation=_get_float(sample, "elevation"),
                    no_data=_get_bool(sample, "noData") or False,
                )
            )
    layer_id = _get_int(root, "layerId")
    return ElevationProfile(
        dataset_id=dataset_id,
        layer_id=layer_id if layer_id is not None else 0,
        sample_count=_get_int(root, "sampleCount") or len(samples),
        line_length_meters=_get_float(root, "lineLengthMeters") or 0.0,
        line_srid=_get_int(root, "lineSrid") or 4326,
        mosaic_rule=_get_str(root, "mosaicRule") or "",
        is_all_no_data=_get_bool(root, "isAllNoData") or False,
        samples=tuple(samples),
        source=_parse_elevation_source(root),
        raw_response=dict(root),
    )
