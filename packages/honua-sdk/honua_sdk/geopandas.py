"""GeoPandas integration for converting geospatial responses to GeoDataFrames.

This module requires the optional ``geopandas`` extra::

    pip install honua-sdk[geopandas]
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import date, datetime
from typing import Any

from ._axis_order import x_first
from ._geopandas_arrow import (
    _available_geometry_column,
    arrow_to_geodataframe,
    parquet_to_geodataframe,
    to_geodataframe,
)
from ._result_crs import (
    _GEOJSON_DEFAULT_CRS,
    _WKID_TO_EPSG,
    _crs_for_typed,
    _crs_from_spatial_reference,
    _normalize_geojson_crs_identifier,
    _result_coordinate_crs,
    _result_crs,
)

__all__ = [
    "arrow_to_geodataframe",
    "features_to_geodataframe",
    "geodataframe_to_features",
    "geodataframe_to_geojson",
    "ogc_features_to_geodataframe",
    "parquet_to_geodataframe",
    "result_to_geodataframe",
    "stac_items_to_geodataframe",
    "to_geodataframe",
    "typed_features_to_geodataframe",
]

try:
    import geopandas as gpd
    import pandas as pd
    from pyproj import CRS
    from pyproj.exceptions import CRSError
    from shapely.geometry import (
        LinearRing,
        MultiLineString,
        MultiPoint,
        Point,
        Polygon,
    )
    from shapely.geometry import (
        shape as _shape,
    )

    _HAS_DEPS = True
except ImportError:
    _HAS_DEPS = False


#: Keys of ``GeoDataFrame.attrs`` that tell a write which columns are not fields of the layer.
_ADDED_COLUMNS_ATTR = "honua_sdk_added_columns"
_OBJECT_ID_FIELD_ATTR = "honua_sdk_object_id_field"


def sdk_added_columns(gdf: gpd.GeoDataFrame) -> list[str]:
    """Return the columns that the SDK added when it built *gdf*, such as ``id``."""
    return list(gdf.attrs.get(_ADDED_COLUMNS_ATTR, ()))


def sdk_object_id_field(gdf: gpd.GeoDataFrame) -> str | None:
    """Return the object ID field of the layer that *gdf* was read from, if the reply named it."""
    field = gdf.attrs.get(_OBJECT_ID_FIELD_ATTR)
    return field if isinstance(field, str) else None


def _ensure_deps() -> None:
    if not _HAS_DEPS:
        raise ImportError(
            "geopandas and shapely are required for GeoPandas integration. "
            "Install them with:  pip install honua-sdk[geopandas]"
        )


_MAX_WKID_DIGITS = len(str(2**31 - 1))
#: EPSG code for WGS84 longitude/latitude (the GeoJSON default CRS).
_WGS84_EPSG = 4326
#: EPSG code for Web Mercator, and the legacy non-EPSG ``wkid`` for the same CRS.
_WEB_MERCATOR_EPSG = 3857
_WEB_MERCATOR_LEGACY_WKID = 102100


def _crs_from_geojson(feature_collection: Mapping[str, Any]) -> str | None:
    """Derive a CRS string from a GeoJSON feature collection."""
    raw_crs = feature_collection.get("coordRefSys") or feature_collection.get("crs") or None
    if raw_crs is None:
        return _geojson_fallback_crs(feature_collection)

    if isinstance(raw_crs, str):
        return _normalize_geojson_crs_identifier(raw_crs)

    if isinstance(raw_crs, Mapping):
        properties = raw_crs.get("properties")
        if isinstance(properties, Mapping):
            for key in ("name", "href", "code"):
                value = properties.get(key)
                if isinstance(value, str):
                    return _normalize_geojson_crs_identifier(value)

        for key in ("name", "href", "code"):
            value = raw_crs.get(key)
            if isinstance(value, str):
                return _normalize_geojson_crs_identifier(value)

    return None


def _geojson_fallback_crs(feature_collection: Mapping[str, Any]) -> str | None:
    if feature_collection.get("crs") is not None:
        return _GEOJSON_DEFAULT_CRS
    reference = feature_collection.get("honua:spatialReference")
    if isinstance(reference, Mapping) and reference.get("schemaVersion") == "honua.feature-crs/v1":
        return _crs_from_feature_artifact(reference)
    return _crs_from_legacy_feature_artifact(reference)


def _crs_from_legacy_feature_artifact(reference: Any) -> str | None:
    if not isinstance(reference, Mapping):
        return _GEOJSON_DEFAULT_CRS
    fallback: str | None = _GEOJSON_DEFAULT_CRS
    for key in ("latestWkid", "wkid"):
        code = reference.get(key)
        if isinstance(code, str):
            code = code.strip().removeprefix("+").lstrip("0")
            if len(code) <= _MAX_WKID_DIGITS and code.isdecimal():
                code = int(code)
        if type(code) is float and code.is_integer():
            code = int(code)
        if type(code) is not int or code <= 0:
            continue
        crs = _format_artifact_crs(code)
        if crs is not None:
            return crs
        fallback = None
    wkt = reference.get("wkt")
    if not isinstance(wkt, str) or not wkt.strip():
        return fallback

    try:
        return str(CRS.from_wkt(wkt).to_string())
    except CRSError:
        return fallback


def _crs_from_feature_artifact(reference: Mapping[str, Any]) -> str | None:
    if reference.get("state") != "known":
        return None
    srid = reference.get("srid")
    if type(srid) is int and srid > 0:
        return _format_artifact_crs(srid)
    return None


def _format_artifact_crs(srid: int) -> str | None:
    if srid in _WKID_TO_EPSG:
        return _WKID_TO_EPSG[srid]
    for authority in ("EPSG", "ESRI"):
        try:
            return str(CRS.from_authority(authority, str(srid)).to_string())
        except CRSError:
            continue
    return None


# GeoServices JSON geometry -> Shapely


def _coord_is_missing(value: Any) -> bool:
    """Whether a GeoServices REST point coordinate is absent/NaN and yields no geometry.

    GeoServices REST encodes "no geometry" points as ``None`` or ``NaN`` coordinates.
    Building ``Point(nan, nan)`` would produce an invalid geometry that leaks
    NaN coordinates downstream, so such coordinates are treated as missing.
    """
    if value is None:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


_MIN_2D_LEN = 2


def _normalize_geoservices_coord(
    coord: Any,
    *,
    has_z: bool,
    has_m: bool,
) -> tuple[float, ...]:
    """Slice a GeoServices coordinate vertex for Shapely (2D or 3D, never 4D/M-as-Z)."""
    x = float(coord[0])
    y = float(coord[1])
    if len(coord) <= _MIN_2D_LEN or (has_m and not has_z):
        return (x, y)
    z = coord[2]
    if _coord_is_missing(z):
        return (x, y)
    return (x, y, float(z))


def _geoservices_geometry_to_shapely(  # noqa: PLR0911, PLR0912 -- geometry type dispatch
    geom: dict[str, Any] | None,
    *,
    default_has_z: bool = False,
    default_has_m: bool = False,
) -> Any:
    """Convert a single GeoServices JSON geometry dict to a Shapely geometry.

    Returns ``None`` when *geom* is ``None`` or empty.
    """
    if geom is None:
        return None

    has_z = bool(geom["hasZ"]) if "hasZ" in geom else default_has_z
    has_m = bool(geom["hasM"]) if "hasM" in geom else default_has_m

    if "x" in geom and "y" in geom:
        x = geom["x"]
        y = geom["y"]
        # GeoServices REST represents null-island-style "no geometry" as NaN coords.
        if _coord_is_missing(x) or _coord_is_missing(y):
            return None
        z = geom.get("z")
        if z is not None and not _coord_is_missing(z) and geom.get("hasZ") is not False:
            return Point(x, y, z)
        return Point(x, y)

    if "points" in geom:
        pts = geom["points"]
        if not pts:
            return None
        return MultiPoint([Point(*_normalize_geoservices_coord(p, has_z=has_z, has_m=has_m)) for p in pts])

    if "paths" in geom:
        paths = geom["paths"]
        if not paths:
            return None
        lines = [[_normalize_geoservices_coord(v, has_z=has_z, has_m=has_m) for v in path] for path in paths]
        if len(lines) == 1:
            from shapely.geometry import LineString

            return LineString(lines[0])
        return MultiLineString(lines)

    if "rings" in geom:
        rings = geom["rings"]
        if not rings:
            return None
        # GeoServices JSON encodes polygons as a flat list of rings.  By spec,
        # exterior rings are clockwise (not CCW) and holes are CCW, but
        # many real-world services emit rings with inconsistent winding.
        # We use a robust heuristic: a ring whose absolute area is large
        # is exterior; a ring that is CCW (opposite of GeoServices REST's exterior
        # convention) AND follows an exterior ring is a hole.  The first
        # ring is always treated as an exterior.
        exteriors: list[list[tuple[float, ...]]] = []
        holes_for: list[list[list[tuple[float, ...]]]] = []

        for idx, ring_coords in enumerate(rings):
            coords = [_normalize_geoservices_coord(c, has_z=has_z, has_m=has_m) for c in ring_coords]
            lr = LinearRing(coords)
            # First ring is always exterior.  Subsequent rings:
            # if CCW it's a hole (GeoServices convention), otherwise exterior.
            if idx == 0 or not lr.is_ccw:
                exteriors.append(coords)
                holes_for.append([])
            # Hole - attach to most recent exterior
            elif holes_for:
                holes_for[-1].append(coords)

        if not exteriors:
            return None

        if len(exteriors) == 1:
            return Polygon(exteriors[0], holes_for[0])

        from shapely.geometry import MultiPolygon

        return MultiPolygon(
            [
                (ext, holes)
                for ext, holes in zip(exteriors, holes_for, strict=True)
            ]
        )

    return None


# Shapely -> GeoServices JSON geometry


def _with_has_z(payload: dict[str, Any], *, has_z: bool) -> dict[str, Any]:
    if has_z:
        payload["hasZ"] = True
    return payload


def _shapely_to_geoservices_geometry(geom: Any) -> dict[str, Any] | None:  # noqa: PLR0911 -- geometry type dispatch
    """Convert a Shapely geometry to a GeoServices JSON geometry dict.

    Returns ``None`` when *geom* is ``None`` or empty.
    """
    if geom is None or getattr(geom, "is_empty", False):
        return None

    from shapely.geometry import (
        LineString,
    )
    from shapely.geometry import (
        MultiLineString as _MLS,
    )
    from shapely.geometry import (
        MultiPoint as _MP,
    )
    from shapely.geometry import (
        MultiPolygon as _MPoly,
    )
    from shapely.geometry import (
        Point as _Pt,
    )
    from shapely.geometry import (
        Polygon as _Poly,
    )
    from shapely.geometry.polygon import orient as _orient

    has_z = bool(getattr(geom, "has_z", False))

    if isinstance(geom, _Pt):
        if has_z:
            return {"x": geom.x, "y": geom.y, "z": geom.z, "hasZ": True}
        return {"x": geom.x, "y": geom.y}

    if isinstance(geom, _MP):
        return _with_has_z({"points": [list(p.coords[0]) for p in geom.geoms]}, has_z=has_z)

    if isinstance(geom, LineString):
        return _with_has_z({"paths": [[list(c) for c in geom.coords]]}, has_z=has_z)

    if isinstance(geom, _MLS):
        return _with_has_z({"paths": [[list(c) for c in line.coords] for line in geom.geoms]}, has_z=has_z)

    if isinstance(geom, _Poly):
        # GeoServices convention: exterior rings are clockwise, holes counter-clockwise.
        # ``orient(..., sign=-1.0)`` yields a CW exterior and CCW interiors.
        oriented = _orient(geom, sign=-1.0)
        rings: list[list[list[float]]] = [[list(c) for c in oriented.exterior.coords]]
        rings.extend([list(c) for c in interior.coords] for interior in oriented.interiors)
        return _with_has_z({"rings": rings}, has_z=has_z)

    if isinstance(geom, _MPoly):
        rings_all: list[list[list[float]]] = []
        for poly in geom.geoms:
            oriented = _orient(poly, sign=-1.0)
            rings_all.append([list(c) for c in oriented.exterior.coords])
            rings_all.extend([list(c) for c in interior.coords] for interior in oriented.interiors)
        return _with_has_z({"rings": rings_all}, has_z=has_z)

    raise TypeError(f"Unsupported geometry type: {type(geom).__name__}")


# Typed-model -> GeoDataFrame (the SEDF-equivalent first-class path)


def typed_features_to_geodataframe(
    features: Any,
    *,
    crs: Any = None,
    default_geojson_crs: bool = True,
) -> gpd.GeoDataFrame:
    """Build a GeoDataFrame from typed ``Feature`` / ``QueryFeature`` objects.

    Each feature contributes its attribute mapping (``attributes`` for
    :class:`~honua_sdk.models.Feature`, ``properties`` for
    :class:`~honua_sdk.models.QueryFeature`) as a row and its geometry — via the
    feature's first-class ``__geo_interface__`` bridge — as the geometry column.
    One call turns a query result into geopandas without round-tripping through
    ``result.raw``.

    Parameters
    ----------
    features:
        Iterable of :class:`Feature` / :class:`QueryFeature` instances.
    crs:
        Optional CRS hint (WKID int, EPSG string, or CRS identifier). When
        omitted, GeoJSON-shaped sources default to ``EPSG:4326`` unless
        *default_geojson_crs* is ``False``.
    """
    resolved = _crs_for_typed(crs, fallback=_GEOJSON_DEFAULT_CRS if default_geojson_crs else None)
    return _typed_features_frame(features, resolved, None)


def _typed_features_frame(features: Any, crs: str | None, coordinate_crs: str | None) -> gpd.GeoDataFrame:
    """Build the frame of typed features, labelled *crs*, from coordinates in the axis order of *coordinate_crs*."""
    _ensure_deps()

    rows: list[dict[str, Any]] = []
    geometries: list[Any] = []
    has_id_field = False
    object_id_field: str | None = None
    for feature in features:
        attrs = getattr(feature, "attributes", None)
        if attrs is None:
            attrs = getattr(feature, "properties", {})
        object_id_field = object_id_field or getattr(attrs, "object_id_field", None)
        row = dict(attrs)
        feature_id = getattr(feature, "id", None)
        if "id" in row:
            has_id_field = True
        elif feature_id is not None:
            row["id"] = feature_id
        rows.append(row)
        geo = feature.__geo_interface__
        geometries.append(_shape(x_first(geo, coordinate_crs)) if geo else None)

    frame = pd.DataFrame(rows, dtype=object)
    geometry_name = _available_geometry_column(frame.columns)
    frame[geometry_name] = geometries
    gdf = gpd.GeoDataFrame(frame, geometry=geometry_name)
    if crs is not None:
        gdf = gdf.set_crs(crs)
    if not has_id_field and "id" in gdf.columns:
        gdf.attrs[_ADDED_COLUMNS_ATTR] = ["id"]
    if object_id_field is not None:
        gdf.attrs[_OBJECT_ID_FIELD_ATTR] = object_id_field
    return gdf


def result_to_geodataframe(result: Any) -> gpd.GeoDataFrame:
    """Convert a canonical :class:`~honua_sdk.models.Result` to a GeoDataFrame.

    The CRS is the one the response states. A response that states none gets the
    GeoJSON default ``EPSG:4326``, or no CRS when the query asked for one. The
    frame holds x, y, also when the CRS puts north first.
    """
    requested_crs = getattr(getattr(result, "query", None), "crs", None)
    crs = _result_crs(result) or (_GEOJSON_DEFAULT_CRS if requested_crs is None else None)
    return _typed_features_frame(result.features, crs, _result_coordinate_crs(result))


# Public API


def features_to_geodataframe(
    response: dict[str, Any],
) -> gpd.GeoDataFrame:
    """Convert a GeoServices JSON feature-query response to a GeoDataFrame.

    Parameters
    ----------
    response:
        The raw dict returned by :pymeth:`HonuaClient.query_features`.
        Expected keys: ``features`` (list) and optionally
        ``spatialReference``.

    Returns
    -------
    geopandas.GeoDataFrame
        A GeoDataFrame with attributes as columns, a ``geometry`` column
        built from the GeoServices JSON geometries, and the CRS set when a
        spatial reference is present.
    """
    _ensure_deps()

    features = response.get("features", [])
    spatial_ref = response.get("spatialReference")
    crs = _crs_from_spatial_reference(spatial_ref)
    default_has_z = bool(response.get("hasZ", False))
    default_has_m = bool(response.get("hasM", False))

    rows: list[dict[str, Any]] = []
    geometries: list[Any] = []

    for feat in features:
        attrs = dict(feat.get("attributes", {}))
        geom = _geoservices_geometry_to_shapely(
            feat.get("geometry"),
            default_has_z=default_has_z,
            default_has_m=default_has_m,
        )
        rows.append(attrs)
        geometries.append(geom)

    gdf = gpd.GeoDataFrame(rows, geometry=geometries)

    if crs is not None:
        gdf = gdf.set_crs(crs)

    return gdf


def ogc_features_to_geodataframe(
    response: dict[str, Any],
) -> gpd.GeoDataFrame:
    """Convert an OGC API Features GeoJSON response to a GeoDataFrame.

    Parameters
    ----------
    response:
        A GeoJSON ``FeatureCollection`` dict, such as the response from
        ``HonuaOgcFeatureCollection.items``.

    Returns
    -------
    geopandas.GeoDataFrame
        A GeoDataFrame with feature ``properties`` as columns, a
        ``geometry`` column built from GeoJSON geometries, top-level
        feature ``id`` values preserved when they do not collide with
        property names, and CRS set from GeoJSON CRS metadata when
        present. GeoJSON responses without CRS metadata default to ``EPSG:4326``.
        Honua feature artifacts with an unknown or mixed frame have no CRS.
        ``coordRefSys``, which holds the CRS of an OGC API Features response,
        also fixes the axis order: the frame holds x, y, also when that CRS
        puts north first.
    """
    return _geojson_feature_collection_to_geodataframe(
        response,
        feature_fields=("id",),
    )


def stac_items_to_geodataframe(
    response: dict[str, Any],
) -> gpd.GeoDataFrame:
    """Convert a STAC ItemCollection or search response to a GeoDataFrame.

    Parameters
    ----------
    response:
        A STAC ``ItemCollection`` or search result dict. STAC item
        collections and search results are GeoJSON ``FeatureCollection``
        objects whose features are STAC Items.

    Returns
    -------
    geopandas.GeoDataFrame
        A GeoDataFrame with item ``properties`` as columns, a
        ``geometry`` column built from item geometries, and common STAC
        item fields such as ``id``, ``collection``, ``bbox``, ``assets``,
        and item ``links`` preserved when they do not collide with
        property names. STAC geometries are treated as ``EPSG:4326`` when
        no explicit CRS metadata is present.
    """
    return _geojson_feature_collection_to_geodataframe(
        response,
        feature_fields=(
            "id",
            "collection",
            "bbox",
            "assets",
            "links",
            "stac_version",
            "stac_extensions",
        ),
    )


def _geojson_feature_collection_to_geodataframe(
    feature_collection: Mapping[str, Any],
    *,
    feature_fields: tuple[str, ...],
) -> gpd.GeoDataFrame:
    _ensure_deps()

    rows: list[dict[str, Any]] = []
    geometries: list[Any] = []

    layer_fields: set[str] = set()
    response_crs = feature_collection.get("coordRefSys")
    coordinate_crs = response_crs if isinstance(response_crs, str) else None

    for feature in feature_collection.get("features", []):
        properties = feature.get("properties")
        row = dict(properties) if isinstance(properties, Mapping) else {}
        layer_fields.update(row)

        for field in feature_fields:
            if field in feature and field not in row:
                row[field] = feature[field]

        geometry = feature.get("geometry")
        rows.append(row)
        geometries.append(_shape(x_first(geometry, coordinate_crs)) if geometry else None)

    frame = pd.DataFrame(rows, dtype=object)
    gdf = gpd.GeoDataFrame(frame, geometry=geometries)
    crs = _crs_from_geojson(feature_collection)
    if crs is not None:
        gdf = gdf.set_crs(crs)
    added = [field for field in feature_fields if field in gdf.columns and field not in layer_fields]
    if added:
        gdf.attrs[_ADDED_COLUMNS_ATTR] = added

    return gdf


def _reproject_to_wgs84(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Reproject *gdf* to ``EPSG:4326`` for GeoJSON export.

    GeoJSON (RFC 7946) is defined in WGS84 longitude/latitude. A GeoDataFrame
    in a projected CRS would otherwise be serialized verbatim and silently
    mislabelled as ``EPSG:4326``, corrupting coordinates. When the frame
    already uses ``EPSG:4326`` (or carries no CRS, where reprojection is
    impossible) it is returned unchanged.
    """
    crs = gdf.crs
    if crs is None or crs.to_epsg() == _WGS84_EPSG:
        return gdf
    return gdf.to_crs(epsg=_WGS84_EPSG)


def geoservices_spatial_reference(crs: Any) -> dict[str, int] | None:
    """Build a GeoServices REST ``spatialReference`` dict from a GeoDataFrame CRS.

    Returns ``None`` when the CRS is absent or has no EPSG or ESRI code, so
    callers omit the key rather than guessing. CRS84 differs from EPSG:4326 only in
    axis order, which GeoServices JSON fixes as x, y. Web Mercator is emitted with the
    GeoServices REST ``wkid`` (``102100``) alongside ``latestWkid`` (``3857``) for maximum
    interoperability with GeoServices REST clients.
    """
    if crs is None:
        return None
    epsg = crs.to_epsg()
    if epsg is None:
        authority = crs.to_authority()
        if authority == ("OGC", "CRS84"):
            return {"wkid": _WGS84_EPSG}
        if authority is not None and authority[0] == "ESRI":
            return {"wkid": int(authority[1])}
        return None
    if epsg == _WEB_MERCATOR_EPSG:
        return {"wkid": _WEB_MERCATOR_LEGACY_WKID, "latestWkid": _WEB_MERCATOR_EPSG}
    return {"wkid": epsg}


def geodataframe_to_features(
    gdf: gpd.GeoDataFrame,
) -> list[dict[str, Any]]:
    """Convert a GeoDataFrame to a list of GeoServices JSON feature dicts.

    :pymeth:`HonuaClient.apply_edits` accepts a GeoDataFrame as it is. Use this
    helper to inspect or change the features first. Columns that the SDK added when
    it built the frame, such as ``id``, are left out.

    Parameters
    ----------
    gdf:
        A GeoDataFrame whose non-geometry columns become ``attributes``
        and whose geometry column becomes a GeoServices JSON ``geometry``.

    Returns
    -------
    list[dict]
        A list of ``{"attributes": {...}, "geometry": {...}}`` dicts
        ready for the ``adds`` or ``updates`` parameter of
        ``apply_edits``. The frame's CRS is preserved by stamping an explicit
        GeoServices REST ``spatialReference`` onto each emitted geometry, so a non-WGS84
        frame is never mislabelled as ``EPSG:4326``.
    """
    _ensure_deps()

    spatial_reference = geoservices_spatial_reference(gdf.crs)
    left_out = {gdf.geometry.name, *sdk_added_columns(gdf)}
    attr_columns = [col for col in gdf.columns if col not in left_out]
    # Build attribute records columnar (one dict per row) instead of boxing a
    # pandas Series per row via ``.iloc`` — the per-row Series is a perf cliff
    # on bulk apply_edits. ``to_dict("records")`` on an empty column selection
    # returns ``[]``, so synthesize empty dicts for the geometry-only case.
    attr_records = (
        gdf[attr_columns].to_dict("records") if attr_columns else [{} for _ in range(len(gdf))]
    )
    geometries = gdf.geometry.to_numpy()

    features: list[dict[str, Any]] = []
    for raw_attrs, geom_obj in zip(attr_records, geometries, strict=True):
        attrs = {col: _json_safe_value(raw_attrs[col]) for col in attr_columns}
        geoservices_geometry = _shapely_to_geoservices_geometry(geom_obj)
        feat: dict[str, Any] = {"attributes": attrs}
        if geoservices_geometry is not None:
            if spatial_reference is not None:
                geoservices_geometry["spatialReference"] = spatial_reference
            feat["geometry"] = geoservices_geometry
        features.append(feat)

    return features


def geodataframe_to_geojson(
    gdf: gpd.GeoDataFrame,
) -> dict[str, Any]:
    """Convert a GeoDataFrame to a GeoJSON ``FeatureCollection`` dict.

    This is the inverse of :func:`ogc_features_to_geodataframe` and is used to
    feed a GeoDataFrame into an OGC API Processes execution as an inline
    ``FeatureCollection`` (see
    :pymeth:`honua_sdk.geoprocessing.HonuaGeoprocessing.execute_dataframe`).

    Parameters
    ----------
    gdf:
        A GeoDataFrame whose non-geometry columns become each feature's
        ``properties`` and whose geometry column becomes a GeoJSON
        ``geometry``.

    Returns
    -------
    dict
        A GeoJSON ``FeatureCollection`` mapping with a ``features`` list.
        Geometries are reprojected to ``EPSG:4326`` (the GeoJSON default CRS)
        when the frame carries a non-WGS84 CRS.
    """
    _ensure_deps()
    return features_in_frame_crs(_reproject_to_wgs84(gdf))


def features_in_frame_crs(gdf: gpd.GeoDataFrame) -> dict[str, Any]:
    """Convert a GeoDataFrame to a GeoJSON ``FeatureCollection`` whose coordinates stay in the CRS of the frame."""
    from shapely.geometry import mapping as _mapping

    attr_columns = [col for col in gdf.columns if col != gdf.geometry.name]
    # Columnar record extraction + a single geometry pass, avoiding a boxed
    # pandas Series per row (see ``geodataframe_to_features``).
    attr_records = (
        gdf[attr_columns].to_dict("records") if attr_columns else [{} for _ in range(len(gdf))]
    )
    geometries = gdf.geometry.to_numpy()

    features: list[dict[str, Any]] = []
    for raw_attrs, geom_obj in zip(attr_records, geometries, strict=True):
        properties = {col: _json_safe_value(raw_attrs[col]) for col in attr_columns}
        feature: dict[str, Any] = {
            "type": "Feature",
            "properties": properties,
            "geometry": None if geom_obj is None or geom_obj.is_empty else _mapping(geom_obj),
        }
        features.append(feature)

    return {"type": "FeatureCollection", "features": features}


def _json_safe_value(value: Any) -> Any:  # noqa: PLR0911 -- value type dispatch
    if value is None:
        return None
    if isinstance(value, dict):
        return {str(key): _json_safe_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe_value(item) for item in value]
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(value, "item"):
        try:
            return value.item()
        except (TypeError, ValueError):
            pass
    return value
