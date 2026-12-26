"""Resolve query and response coordinate systems without loading optional libraries."""

from __future__ import annotations

import re
from collections.abc import Mapping
from functools import lru_cache
from importlib import import_module
from typing import Any

# Well-known GeoServices REST WKID -> EPSG mappings for spatial references that do not
# map 1:1 to an EPSG code.
_WKID_TO_EPSG: dict[int, str] = {
    102100: "EPSG:3857",
    102113: "EPSG:3857",
    900913: "EPSG:3857",
    3857: "EPSG:3857",
    4326: "EPSG:4326",
}
_LARGEST_EPSG_CODE = 32767
MAX_WKID_DIGITS = len(str(2**31 - 1))
#: Longer text is a definition, or no name at all.
_LONGEST_IDENTIFIER = 200
#: The confidence of pyproj that two systems are equivalent, although their names may differ.
_EQUIVALENT_DEFINITION = 70
#: The WKIDs up to ``_LARGEST_EPSG_CODE`` that only the ESRI authority defines.
_LOW_ESRI_CODES = frozenset(
    {*range(2181, 2188), 4305, 20062, 20063, 24721, *range(26761, 26766), *range(26788, 26791), 30591, 30592}
    | {*range(31491, 31496), *range(31917, 31923), 32059, 32060}
)
WGS84_WKID = 4326
_GEOJSON_DEFAULT_CRS = f"EPSG:{WGS84_WKID}"
_OGC_CRS84_URI = "http://www.opengis.net/def/crs/OGC/1.3/CRS84"
_OGC_CRS_URI_PREFIX = "http://www.opengis.net/def/crs/"
#: ``EPSG:4326`` and its URN and URL forms. Definition text and compound systems only contain such a code.
_AUTHORITY_IDENTIFIER = re.compile(
    r"(?:[^\s,?&\[\]]*[:/])?(EPSG|ESRI)[:/](?:[\w.]*[:/])*(\d{1,10})/?", re.IGNORECASE
)
_AUTHORITY_CODE = re.compile(r"(EPSG|ESRI):(\d{1,10})")
#: The reference of coordinates whose coordinate system was asked for or expected, but is not stated.
UNKNOWN_REFERENCE: Mapping[str, Any] = {"state": "unknown"}


def _crs_for_wkid(wkid: int) -> str:
    if wkid in _WKID_TO_EPSG:
        return _WKID_TO_EPSG[wkid]
    is_esri = wkid > _LARGEST_EPSG_CODE or wkid in _LOW_ESRI_CODES
    return f"{'ESRI' if is_esri else 'EPSG'}:{wkid}"


def _is_code(text: str) -> bool:
    return len(text) <= MAX_WKID_DIGITS and text.isdecimal()


def whole_wkid(code: Any) -> int | None:
    """Return *code* as a WKID. JSON writers also send one as text or as a floating-point number."""
    if isinstance(code, str):
        digits = code.strip().removeprefix("+").lstrip("0")
        code = int(digits) if _is_code(digits) else None
    if type(code) is float and code.is_integer():
        code = int(code)
    return code if type(code) is int and code > 0 else None


def spatial_reference_wkid(spatial_ref: Mapping[str, Any] | None) -> int | None:
    """Return the preferred positive integer WKID from a ``spatialReference`` mapping.

    Prefers ``latestWkid``, then ``wkid``, then ``latest_wkid``.
    """
    if not isinstance(spatial_ref, Mapping):
        return None
    for key in ("latestWkid", "wkid", "latest_wkid"):
        wkid = whole_wkid(spatial_ref.get(key))
        if wkid is not None:
            return wkid
    return None


def _parse_authority_text(text: str) -> tuple[str, int] | None:
    cleaned = text.strip()
    if not cleaned or len(cleaned) > _LONGEST_IDENTIFIER:
        return None
    if _is_crs84(cleaned):
        return ("EPSG", WGS84_WKID)
    match = _AUTHORITY_IDENTIFIER.fullmatch(cleaned)
    code = whole_wkid(match[2]) if match is not None else None
    return (match[1].upper(), code) if match is not None and code is not None else None


def parse_srid(value: Any) -> int | None:
    """Parse a positive integer SRID from an int, numeric text, authority code, URN, URL, or mapping.

    Returns ``None`` for booleans, non-positive values, fractional floats, or unreadable input.
    """
    result: int | None = None
    if value is None or isinstance(value, bool):
        return result
    if isinstance(value, Mapping):
        result = spatial_reference_wkid(value)
    else:
        candidate = getattr(value, "factoryCode", value)
        if candidate is not value:
            result = parse_srid(candidate)
        elif (direct := whole_wkid(candidate)) is not None:
            result = direct
        elif isinstance(candidate, str) and (pair := _parse_authority_text(candidate)) is not None:
            result = pair[1]
    return result


def require_authority_code(value: Any) -> str:
    """Parse *value* into an ``AUTHORITY:CODE`` string, keeping the authority, or raise ``ValueError``."""
    if value is None or isinstance(value, bool):
        raise ValueError(f"Unreadable CRS value: {value!r}.")
    if isinstance(value, Mapping):
        wkid = spatial_reference_wkid(value)
        if wkid is not None:
            return _crs_for_wkid(wkid)
        raise ValueError(f"Unreadable CRS mapping: {value!r}.")
    candidate = getattr(value, "factoryCode", value)
    if candidate is not value:
        return require_authority_code(candidate)
    if (direct := whole_wkid(candidate)) is not None:
        return _crs_for_wkid(direct)
    if isinstance(candidate, str) and (pair := _parse_authority_text(candidate)) is not None:
        return f"{pair[0]}:{pair[1]}"
    raise ValueError(f"Unreadable CRS value: {value!r}.")


def _crs_from_spatial_reference(spatial_ref: Mapping[str, Any] | None) -> str | None:
    """Derive a CRS string from a ``spatialReference`` with a WKID, a CRS ``uri`` or a definition as ``wkt``.

    Returns ``None`` when the spatial reference is absent or cannot be mapped.
    """
    if not spatial_ref:
        return None
    wkids = [wkid for key in ("latestWkid", "wkid") if (wkid := whole_wkid(spatial_ref.get(key))) is not None]
    uri, wkt = spatial_ref.get("uri"), spatial_ref.get("wkt")
    named = [_crs_for_wkid(wkid) for wkid in wkids]
    if isinstance(uri, str) and (identifier := _normalize_geojson_crs_identifier(uri)):
        named.append(identifier)
    if not isinstance(wkt, str) or not wkt.strip():
        return named[0] if named else None
    return next(filter(is_registered, named), None) or _described_system(wkt.strip()) or wkt.strip()


@lru_cache
def is_registered(identifier: str) -> bool:
    """Whether the installed registry knows *identifier*. Without a registry, every code counts as known."""
    try:
        pyproj = import_module("pyproj")
    except ImportError:
        return True
    try:
        pyproj.CRS.from_user_input(identifier)
    except (pyproj.exceptions.CRSError, UnicodeError):
        return False
    return True


def reference_from_crs(crs: Any) -> dict[str, Any] | None:
    """Return the ``spatialReference`` of x, y coordinates in *crs*: a WKID if the system has one, else its definition.

    *crs* is an identifier, a WKID, WKT or a CRS object of pyproj. ``None`` means that *crs* names no system.
    """
    if crs is None or isinstance(crs, bool):
        return None
    if not isinstance(crs, int | str):
        return _reference_from_text(_identifier_or_wkt(crs))
    text = _crs_for_typed(crs)
    if text is None:
        return None
    return _reference_from_text(text if _AUTHORITY_CODE.fullmatch(text) else _described_system(text) or text)


def _reference_from_text(text: str) -> dict[str, Any]:
    code = _AUTHORITY_CODE.fullmatch(text)
    wkid = int(code[2]) if code else None
    return {"wkid": wkid} if wkid and _crs_for_wkid(wkid) == text else {"wkt": text}


def _identifier_or_wkt(crs: Any) -> str:
    authority = ":".join(crs.to_authority(min_confidence=_EQUIVALENT_DEFINITION) or ())
    if _is_crs84(authority):
        return _GEOJSON_DEFAULT_CRS
    is_code = _AUTHORITY_CODE.fullmatch(authority) and _has_datum_of(crs, authority)
    return authority if is_code else str(crs.to_wkt())


def _has_datum_of(crs: Any, authority: str) -> bool:
    """Whether *crs* has the datum of *authority*. A code can match a system with no named datum too."""
    registered = type(crs).from_user_input(authority)
    datums = (crs.geodetic_crs, registered.geodetic_crs)
    return None in datums or bool(datums[0].equals(datums[1], ignore_axis_order=True))


@lru_cache
def _described_system(definition: str) -> str | None:
    """Return the EPSG or ESRI code, or else the WKT, of the system that *definition* describes, if pyproj reads it."""
    try:
        return _identifier_or_wkt(import_module("pyproj").CRS.from_user_input(definition))
    except (ImportError, RuntimeError, UnicodeError):
        return None


def geojson_2008_reference(geometry: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
    """Return the reference of the CRS that *geometry* names in its ``crs`` member, or WGS 84 when it has none.

    ``None`` means that there is no geometry.
    """
    if geometry is None:
        return None
    crs = geometry.get("crs")
    if crs is None:
        return {"wkid": WGS84_WKID}
    properties = crs.get("properties") if isinstance(crs, Mapping) else None
    name = properties.get("name") if isinstance(properties, Mapping) else None
    return (reference_from_crs(name) if isinstance(name, str) else None) or UNKNOWN_REFERENCE


def _is_crs84(identifier: str) -> bool:
    name = identifier.strip().upper()
    return name == "CRS84" or name.endswith(("/CRS84", ":CRS84"))


def _normalize_geojson_crs_identifier(identifier: str) -> str | None:
    value = identifier.strip()
    if not value or len(value) > _LONGEST_IDENTIFIER:
        return value or None
    if _is_crs84(value):
        return _GEOJSON_DEFAULT_CRS
    code = _AUTHORITY_IDENTIFIER.fullmatch(value)
    return f"{code[1].upper()}:{code[2]}" if code else value


def _crs_for_typed(crs_hint: Any, *, fallback: str | None = None) -> str | None:
    """Resolve a CRS string from an explicit WKID/EPSG hint or GeoJSON default."""
    if crs_hint is not None:
        if isinstance(crs_hint, int):
            return _crs_for_wkid(crs_hint)
        if isinstance(crs_hint, str):
            text = crs_hint.strip()
            if _is_code(text):
                return _crs_for_wkid(int(text))
            return _normalize_geojson_crs_identifier(text)
    return fallback


def _ogc_crs_uri(crs: int | str) -> str:
    """Return the OGC URI for *crs*. WGS 84 becomes CRS84, which keeps longitude first."""
    resolved = _crs_for_typed(crs)
    if resolved == _GEOJSON_DEFAULT_CRS:
        return _OGC_CRS84_URI
    return crs_uri(resolved) if resolved else str(crs)


def crs_uri(identifier: str) -> str:
    """Return the OGC URI that *identifier* names, with the axis order it defines. Any other text stays as it is."""
    text = identifier.strip().strip("<>")
    if _is_crs84(text):
        return _OGC_CRS84_URI
    code = re.fullmatch(r"(EPSG|ESRI):(\d+)", text, re.IGNORECASE)
    return f"{_OGC_CRS_URI_PREFIX}{code[1].upper()}/0/{code[2]}" if code else text
