"""Shared accepted/refused CRS parsing parity tests across SDK and honua-gp."""

from __future__ import annotations

import pytest

pytest.importorskip("honua_gp")
from honua_gp._process_tools import _coerce_srid
from honua_gp._spatial_select import _srid_from_mapping
from honua_sdk._geocoding_batch import _extract_response_wkid
from honua_sdk._geoprocessing_models import CrsReference
from honua_sdk._geoservices_query import _sr_wkid
from honua_sdk._result_crs import parse_srid, require_authority_code, spatial_reference_wkid
from honua_sdk.models._schema import _srid_from_spatial_reference


@pytest.mark.parametrize(
    ("raw", "expected_srid", "expected_code"),
    [
        (4326, 4326, "EPSG:4326"),
        (4326.0, 4326, "EPSG:4326"),
        ("4326", 4326, "EPSG:4326"),
        ("  +004326 ", 4326, "EPSG:4326"),
        ("EPSG:4326", 4326, "EPSG:4326"),
        ("epsg:3857", 3857, "EPSG:3857"),
        ("ESRI:102100", 102100, "ESRI:102100"),
        ("urn:ogc:def:crs:EPSG::4326", 4326, "EPSG:4326"),
        ("http://www.opengis.net/def/crs/EPSG/0/3857", 3857, "EPSG:3857"),
        ("OGC:CRS84", 4326, "EPSG:4326"),
        ("http://www.opengis.net/def/crs/OGC/1.3/CRS84", 4326, "EPSG:4326"),
        ({"wkid": 102100, "latestWkid": 3857}, 3857, "EPSG:3857"),
        ({"wkid": "4326"}, 4326, "EPSG:4326"),
    ],
)
def test_accepted_crs_spellings_agree(raw: object, expected_srid: int, expected_code: str) -> None:
    assert parse_srid(raw) == expected_srid
    assert require_authority_code(raw) == expected_code
    assert _coerce_srid(raw) == expected_srid


@pytest.mark.parametrize(
    "raw",
    [None, True, False, 0, -4326, 4326.5, "", "   ", "not-a-crs", "EPSG:0", "EPSG:-1", {}],
)
def test_refused_crs_spellings_agree(raw: object) -> None:
    assert parse_srid(raw) is None
    with pytest.raises(ValueError, match="Unreadable CRS"):
        require_authority_code(raw)


def test_spatial_reference_mapping_prefers_latest_wkid_everywhere() -> None:
    sr = {"wkid": 102100, "latestWkid": 3857}
    payload = {"spatialReference": sr}
    assert spatial_reference_wkid(sr) == 3857
    assert spatial_reference_wkid({"wkid": 102100, "latest_wkid": 3857}) == 3857
    assert _extract_response_wkid(payload, 4326) == 3857
    assert _sr_wkid(sr) == 3857
    assert _srid_from_spatial_reference(sr) == 3857
    assert _srid_from_mapping(payload) == 3857


def test_factory_code_is_unwrapped_once_without_recursion() -> None:
    class _LoopingSr:
        @property
        def factoryCode(self) -> _LoopingSr:
            return self

    class _SimpleSr:
        factoryCode = 4326

    assert parse_srid(_SimpleSr()) == 4326
    assert require_authority_code(_SimpleSr()) == "EPSG:4326"
    assert parse_srid(_LoopingSr()) is None
    with pytest.raises(ValueError, match="Unreadable CRS"):
        require_authority_code(_LoopingSr())


def test_spatial_reference_mapping_rejects_bool_and_accepts_string_wkid() -> None:
    assert _srid_from_spatial_reference({"wkid": True}) is None
    assert _srid_from_spatial_reference({"wkid": "4326"}) == 4326
    assert _srid_from_mapping({"spatialReference": {"wkid": "4326"}}) == 4326
    assert _srid_from_mapping({"spatialReference": {"wkid": True}}) is None


def test_crs_reference_preserves_esri_authority_and_normalizes_urn() -> None:
    esri = CrsReference.from_code("ESRI:102100")
    assert esri.authority_code == "ESRI:102100"
    assert esri.srid is None

    urn = CrsReference.from_code("urn:ogc:def:crs:EPSG::3857")
    assert urn.authority_code == "EPSG:3857"
    assert urn.srid == 3857

    with pytest.raises(ValueError, match="Unreadable CRS"):
        CrsReference.from_code("bogus")
