"""Contract tests for Stage 2 Batch 4 (PY-059, PY-060, PY-061)."""

from __future__ import annotations

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, Query, SourceDescriptor, SourceLocator
from honua_sdk.models import StatisticSpec
from honua_sdk.protocols._ows_capabilities import (
    HonuaOwsExceptionError,
    parse_wfs_capabilities,
    parse_wms_capabilities,
    parse_wmts_capabilities,
)

WFS_CAPS = """<?xml version="1.0" encoding="UTF-8"?>
<wfs:WFS_Capabilities version="2.0.0" xmlns:wfs="http://www.opengis.net/wfs/2.0" xmlns:ows="http://www.opengis.net/ows/1.1">
  <FeatureTypeList>
    <FeatureType>
      <Name>honua:parcels</Name>
      <Title>Maui Parcels</Title>
      <DefaultCRS>urn:ogc:def:crs:EPSG::4326</DefaultCRS>
      <OtherCRS>urn:ogc:def:crs:EPSG::3857</OtherCRS>
      <ows:WGS84BoundingBox>
        <ows:LowerCorner>-156.7 20.5</ows:LowerCorner>
        <ows:UpperCorner>-155.9 21.1</ows:UpperCorner>
      </ows:WGS84BoundingBox>
    </FeatureType>
  </FeatureTypeList>
</wfs:WFS_Capabilities>
"""

WMS_CAPS = """<?xml version="1.0" encoding="UTF-8"?>
<WMS_Capabilities version="1.3.0">
  <Capability>
    <Layer>
      <Title>Root</Title>
      <Layer>
        <Name>roads</Name>
        <Title>Roads</Title>
        <CRS>EPSG:4326</CRS>
        <CRS>EPSG:3857</CRS>
        <EX_GeographicBoundingBox>
          <westBoundLongitude>-156.7</westBoundLongitude>
          <eastBoundLongitude>-155.9</eastBoundLongitude>
          <southBoundLatitude>20.5</southBoundLatitude>
          <northBoundLatitude>21.1</northBoundLatitude>
        </EX_GeographicBoundingBox>
        <Dimension name="time">2025-01-01,2026-01-01</Dimension>
        <Style><Name>default</Name></Style>
      </Layer>
    </Layer>
  </Capability>
</WMS_Capabilities>
"""

WMTS_CAPS = """<?xml version="1.0" encoding="UTF-8"?>
<Capabilities version="1.0.0">
  <Contents>
    <Layer>
      <ows:Title>Basemap</ows:Title>
      <ows:Identifier>basemap</ows:Identifier>
      <Style><ows:Identifier>default</ows:Identifier></Style>
      <Format>image/png</Format>
      <TileMatrixSetLink><TileMatrixSet>WebMercatorQuad</TileMatrixSet></TileMatrixSetLink>
      <ows:WGS84BoundingBox>
        <ows:LowerCorner>-180 -85</ows:LowerCorner>
        <ows:UpperCorner>180 85</ows:UpperCorner>
      </ows:WGS84BoundingBox>
    </Layer>
  </Contents>
</Capabilities>
"""

OWS_EXC = """<ows:ExceptionReport version="2.0.0"><ows:Exception exceptionCode="InvalidParameterValue" locator="typeNames"><ows:ExceptionText>Unknown layer</ows:ExceptionText></ows:Exception></ows:ExceptionReport>"""
WMS_EXC = """<ServiceExceptionReport><ServiceException code="LayerNotDefined">No such layer</ServiceException></ServiceExceptionReport>"""


def test_statistic_spec_validation_and_source_count_statistics() -> None:
    spec = StatisticSpec("acres", "sum", "total_acres")
    assert spec.to_dict() == {
        "statisticType": "sum",
        "onStatisticField": "acres",
        "outStatisticFieldName": "total_acres",
    }
    assert StatisticSpec("acres", "avg").output_name == "avg_acres"
    with pytest.raises(ValueError, match="Unsupported statistic_type"):
        StatisticSpec("acres", "median")  # type: ignore[arg-type]

    seen_params: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_params.append(dict(request.url.params))
        if request.url.params.get("returnCountOnly") == "true":
            return httpx.Response(200, json={"count": 50000})
        return httpx.Response(200, json={"features": [{"attributes": {"zone": "R1", "total_acres": 1234.5}}]})

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(handler)) as client:
        src = client.source(
            SourceDescriptor(
                id="parcels",
                protocol="geoservices-feature-service",
                locator=SourceLocator(service_id="parcels", layer_id=0),
            )
        )
        assert src.count(where="zone = 'R1'") == 50000
        stats = src.statistics([spec], group_by="zone")
        assert stats.aggregate_rows == ({"zone": "R1", "total_acres": 1234.5},)
        assert seen_params[0]["returnCountOnly"] == "true"
        with pytest.raises(ValueError, match="at least one StatisticSpec"):
            src.statistics([])


@pytest.mark.anyio
async def test_async_source_count_and_statistics() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("returnCountOnly") == "true":
            return httpx.Response(200, json={"count": 42})
        return httpx.Response(200, json={"features": [{"attributes": {"sum_pop": 900}}]})

    async with AsyncHonuaClient("https://demo.honua.io", transport=httpx.MockTransport(handler)) as client:
        src = client.source(
            SourceDescriptor(
                id="cities",
                protocol="geoservices-feature-service",
                locator=SourceLocator(service_id="cities", layer_id=0),
            )
        )
        assert await src.count() == 42
        res = await src.statistics([StatisticSpec("pop", "sum")])
        assert res.aggregate_rows == ({"sum_pop": 900},)


def test_wfs_wms_wmts_capabilities_parsers_and_exceptions() -> None:
    wfs = parse_wfs_capabilities(WFS_CAPS)
    assert wfs.version == "2.0.0"
    assert wfs.names() == ("honua:parcels",)
    assert wfs.feature_types[0].bbox == (-156.7, 20.5, -155.9, 21.1)

    wms = parse_wms_capabilities(WMS_CAPS)
    roads = wms.layer("roads")
    assert roads.crs == ("EPSG:4326", "EPSG:3857")
    assert roads.styles == ("default",)
    assert roads.time_values == ("2025-01-01", "2026-01-01")
    with pytest.raises(ValueError, match="Unknown WMS layer 'nope'.*roads"):
        wms.layer("nope")

    wmts = parse_wmts_capabilities(WMTS_CAPS)
    bm = wmts.layer("basemap")
    assert bm.tile_matrix_sets == ("WebMercatorQuad",)
    assert bm.formats == ("image/png",)
    with pytest.raises(ValueError, match="Unknown WMTS layer 'nope'.*basemap"):
        wmts.layer("nope")

    with pytest.raises(HonuaOwsExceptionError, match="InvalidParameterValue"):
        parse_wfs_capabilities(OWS_EXC)
    with pytest.raises(HonuaOwsExceptionError, match="LayerNotDefined"):
        parse_wms_capabilities(WMS_EXC)


def test_protocol_clients_expose_parsed_capabilities() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/wfs":
            return httpx.Response(200, text=WFS_CAPS)
        if request.url.path.endswith("/wms"):
            return httpx.Response(200, text=WMS_CAPS)
        if request.url.path.endswith("/wmts"):
            return httpx.Response(200, text=WMTS_CAPS)
        return httpx.Response(404)

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(handler)) as client:
        assert client.wfs().parsed_capabilities().names() == ("honua:parcels",)
        assert client.wms("demo").parsed_capabilities().layer("roads").title == "Roads"
        assert client.wmts("demo").parsed_capabilities().layer("basemap").title == "Basemap"
        # Unused import guard: verify Query stays importable.
        assert Query(where="1=1").where == "1=1"


def test_layer_reader_count_propagates_auth_and_falls_back_on_unsupported() -> None:
    from honua_gp._layer_reads import LayerReader
    from honua_sdk.errors import HonuaAuthError, HonuaCapabilityNotSupportedError, HonuaResponseError

    class _StubSource:
        def __init__(self, exc: Exception) -> None:
            self._exc = exc
            self.query_calls = 0

        def count(self, *, where: str | None = None) -> int:
            del where
            raise self._exc

        def query(self, *, where: str | None = None) -> object:
            del where
            self.query_calls += 1
            return type("_Result", (), {"total_count": 7, "features": ()})()

    auth_source = _StubSource(HonuaAuthError(401, "unauthorized"))
    auth_reader = LayerReader(source=auth_source)
    with pytest.raises(HonuaAuthError):
        auth_reader.count()
    assert auth_source.query_calls == 0

    for fallback_exc in (
        HonuaCapabilityNotSupportedError("count", "wfs"),
        HonuaResponseError(200, "missing total_count"),
    ):
        src = _StubSource(fallback_exc)
        reader = LayerReader(source=src)
        assert reader.count() == 7
        assert src.query_calls == 1


def test_empty_style_element_does_not_capture_sibling_name() -> None:
    xml = """<WMS_Capabilities version="1.3.0"><Capability><Layer>
      <Name>roads</Name><Style></Style><Style><Name>paved</Name></Style>
    </Layer></Capability></WMS_Capabilities>"""
    roads = parse_wms_capabilities(xml).layer("roads")
    assert roads.styles == ("paved",)
