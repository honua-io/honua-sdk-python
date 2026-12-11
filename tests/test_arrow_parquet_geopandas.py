"""Tests for Arrow/GeoParquet -> GeoPandas conversion and Source/Result columnar paths."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from honua_sdk import (
    AsyncHonuaClient,
    HonuaClient,
    Query,
    Result,
    SourceDescriptor,
    SourceLocator,
)
from honua_sdk._source_columnar import build_columnar_source_call
from honua_sdk.arrow import decode_arrow_ipc, decode_parquet
from honua_sdk.errors import HonuaCapabilityNotSupportedError

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "columnar"
ARROW_FIXTURE = FIXTURES_DIR / "parcels_4326.arrows"
PARQUET_3857_FIXTURE = FIXTURES_DIR / "parcels_3857.parquet"
PARQUET_CRS84_FIXTURE = FIXTURES_DIR / "points_crs84.parquet"


def test_source_columnar_validation_errors() -> None:
    with HonuaClient("https://honua.example", transport=httpx.MockTransport(lambda r: httpx.Response(200))) as client:
        ogc_src = client.source(
            SourceDescriptor(
                id="parcels",
                protocol="ogc-features",
                locator=SourceLocator(collection_id="parcels"),
            )
        )
        with pytest.raises(ValueError, match="geoservices-feature-service"):
            ogc_src.to_geodataframe(source="arrow")

        fs_src = client.source(
            SourceDescriptor(
                id="parcels",
                protocol="geoservices-feature-service",
                locator=SourceLocator(service_id="parcels", layer_id=0),
            )
        )
        with pytest.raises(ValueError, match="Unsupported Source.to_geodataframe source"):
            fs_src.to_geodataframe(source="csv")


@pytest.mark.anyio
async def test_async_source_columnar_validation_errors() -> None:
    async with AsyncHonuaClient(
        "https://honua.example", transport=httpx.MockTransport(lambda r: httpx.Response(200))
    ) as client:
        ogc_src = client.source(
            SourceDescriptor(
                id="parcels",
                protocol="ogc-features",
                locator=SourceLocator(collection_id="parcels"),
            )
        )
        with pytest.raises(ValueError, match="geoservices-feature-service"):
            await ogc_src.to_geodataframe(source="arrow")

        fs_src = client.source(
            SourceDescriptor(
                id="parcels",
                protocol="geoservices-feature-service",
                locator=SourceLocator(service_id="parcels", layer_id=0),
            )
        )
        with pytest.raises(ValueError, match="Unsupported AsyncSource.to_geodataframe source"):
            await fs_src.to_geodataframe(source="csv")


def test_arrow_to_geodataframe_fast_path_and_crs() -> None:
    pytest.importorskip("pyarrow")
    gpd = pytest.importorskip("geopandas")
    from honua_sdk.geopandas import arrow_to_geodataframe, to_geodataframe

    table = decode_arrow_ipc(ARROW_FIXTURE.read_bytes())
    gdf = to_geodataframe(table, source="arrow")

    assert isinstance(gdf, gpd.GeoDataFrame)
    assert len(gdf) == 3
    assert gdf.crs is not None
    assert gdf.crs.to_epsg() == 4326
    assert list(gdf["parcel_id"]) == ["HI-001", "HI-002", "HI-003"]
    assert gdf.geometry.iloc[0].geom_type == "Polygon"
    assert gdf.geometry.iloc[2] is None

    assert arrow_to_geodataframe(table).crs.to_epsg() == 4326
    assert arrow_to_geodataframe(table, crs=3857).crs.to_epsg() == 3857


def test_arrow_to_geodataframe_wkb_fallback_when_from_arrow_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("pyarrow")
    gpd = pytest.importorskip("geopandas")
    from honua_sdk.geopandas import arrow_to_geodataframe

    monkeypatch.setattr(gpd.GeoDataFrame, "from_arrow", None, raising=False)
    table = decode_arrow_ipc(ARROW_FIXTURE.read_bytes())
    gdf = arrow_to_geodataframe(table)

    assert isinstance(gdf, gpd.GeoDataFrame)
    assert len(gdf) == 3
    assert gdf.crs is not None
    assert gdf.crs.to_epsg() == 4326
    assert gdf.geometry.iloc[0].geom_type == "Polygon"
    assert gdf.geometry.iloc[2] is None


def test_parquet_to_geodataframe_3857_and_default_crs84() -> None:
    pytest.importorskip("pyarrow")
    gpd = pytest.importorskip("geopandas")
    from honua_sdk.geopandas import parquet_to_geodataframe, to_geodataframe

    raw_3857 = PARQUET_3857_FIXTURE.read_bytes()
    gdf_bytes = parquet_to_geodataframe(raw_3857)
    assert isinstance(gdf_bytes, gpd.GeoDataFrame)
    assert gdf_bytes.crs.to_epsg() == 3857
    assert gdf_bytes.geometry.iloc[0].geom_type == "Polygon"

    table_3857 = decode_parquet(raw_3857)
    assert to_geodataframe(table_3857, source="arrow").crs.to_epsg() == 3857
    assert to_geodataframe(raw_3857).crs.to_epsg() == 3857
    assert to_geodataframe(ARROW_FIXTURE.read_bytes()).crs.to_epsg() == 4326
    assert to_geodataframe(ARROW_FIXTURE.read_bytes(), source="arrow").crs.to_epsg() == 4326
    assert to_geodataframe(raw_3857, source="parquet").crs.to_epsg() == 3857

    gdf_crs84 = parquet_to_geodataframe(PARQUET_CRS84_FIXTURE.read_bytes())
    assert gdf_crs84.crs.to_epsg() == 4326
    assert list(gdf_crs84["name"]) == ["Honolulu", "Hilo"]
    assert gdf_crs84.geometry.iloc[0].geom_type == "Point"


def test_arrow_to_geodataframe_edge_cases() -> None:
    pa = pytest.importorskip("pyarrow")
    pytest.importorskip("geopandas")
    shapely = pytest.importorskip("shapely")
    from shapely.geometry import Point

    from honua_sdk.geopandas import arrow_to_geodataframe, to_geodataframe

    no_geom = pa.table({"objectid": [1, 2], "label": ["a", "b"]})
    assert list(arrow_to_geodataframe(no_geom)["label"]) == ["a", "b"]

    pt_wkb = shapely.to_wkb(Point(10.0, 20.0))
    minimal_proj = {"id": {"authority": "EPSG", "code": 3857}}
    custom_schema = pa.schema(
        [
            pa.field("id", pa.int64()),
            pa.field(
                "shape",
                pa.binary(),
                metadata={
                    b"ARROW:extension:name": b"geoarrow.wkb",
                    b"ARROW:extension:metadata": json.dumps({"crs": minimal_proj}).encode("utf-8"),
                },
            ),
        ]
    )
    custom_table = pa.table(
        [pa.array([1], type=pa.int64()), pa.array([pt_wkb], type=pa.binary())],
        schema=custom_schema,
    )
    gdf_custom = arrow_to_geodataframe(custom_table)
    assert gdf_custom.geometry.name == "shape"
    assert gdf_custom.crs.to_epsg() == 3857

    null_crs_schema = pa.schema(
        [pa.field("geometry", pa.binary())],
        metadata={
            b"geo": json.dumps(
                {"version": "1.1.0", "primary_column": "geometry", "columns": {"geometry": {"encoding": "WKB", "crs": None}}}
            ).encode("utf-8")
        },
    )
    null_crs_table = pa.table([pa.array([pt_wkb], type=pa.binary())], schema=null_crs_schema)
    gdf_null_crs = arrow_to_geodataframe(null_crs_table)
    assert gdf_null_crs.crs is None
    assert len(gdf_null_crs) == 1

    with pytest.raises(ValueError, match="not found in Arrow table columns"):
        arrow_to_geodataframe(no_geom, geometry_column="missing_geom")
    with pytest.raises(ValueError, match="Unsupported GeoDataFrame source"):
        to_geodataframe(no_geom, source="shapefile")
    with pytest.raises(TypeError, match="Cannot convert object of type int"):
        to_geodataframe(12345)


def test_result_and_source_to_geodataframe_arrow_and_parquet() -> None:
    pytest.importorskip("pyarrow")
    gpd = pytest.importorskip("geopandas")
    from honua_sdk.geopandas import to_geodataframe

    arrow_bytes = ARROW_FIXTURE.read_bytes()
    parquet_bytes = PARQUET_3857_FIXTURE.read_bytes()
    rows_by_filter = {"assessed_value > 0": 3, "1=1": 1}
    table = decode_arrow_ipc(arrow_bytes)

    res_with_arrow: Result[Any] = Result(raw={"arrow_table": table})
    gdf_res = res_with_arrow.to_geodataframe(source="arrow")
    assert isinstance(gdf_res, gpd.GeoDataFrame)
    assert gdf_res.crs.to_epsg() == 4326
    assert res_with_arrow.to_geodataframe().crs.to_epsg() == 4326
    assert to_geodataframe(res_with_arrow, source="arrow").crs.to_epsg() == 4326

    empty_res: Result[Any] = Result()
    with pytest.raises(ValueError, match="does not carry an Arrow table"):
        empty_res.to_geodataframe(source="arrow")
    with pytest.raises(ValueError, match="Unsupported Result.to_geodataframe source"):
        empty_res.to_geodataframe(source="xml")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("returnCountOnly") == "true":
            return httpx.Response(200, json={"count": rows_by_filter[request.url.params["where"]]})
        if request.url.params.get("f") == "arrow":
            return httpx.Response(200, content=arrow_bytes, headers={"content-type": "application/vnd.apache.arrow.stream"})
        return httpx.Response(200, content=parquet_bytes, headers={"content-type": "application/vnd.apache.parquet"})

    with HonuaClient("https://honua.example", transport=httpx.MockTransport(handler)) as client:
        src = client.source(
            SourceDescriptor(
                id="parcels",
                protocol="geoservices-feature-service",
                locator=SourceLocator(service_id="parcels", layer_id=0),
            )
        )
        gdf_arrow = src.to_geodataframe(Query(where="assessed_value > 0"), source="arrow")
        gdf_parquet = src.to_geodataframe(Query(where="1=1", crs=3857), source="parquet")

    assert gdf_arrow.crs.to_epsg() == 4326
    assert len(gdf_arrow) == 3
    assert gdf_parquet.crs.to_epsg() == 3857
    assert len(gdf_parquet) == 1


@pytest.mark.anyio
async def test_async_source_to_geodataframe_arrow_and_parquet() -> None:
    pytest.importorskip("pyarrow")
    pytest.importorskip("geopandas")

    arrow_bytes = ARROW_FIXTURE.read_bytes()
    parquet_bytes = PARQUET_CRS84_FIXTURE.read_bytes()
    rows_by_filter = {"assessed_value > 0": 3, "1=1": 2}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("returnCountOnly") == "true":
            return httpx.Response(200, json={"count": rows_by_filter[request.url.params["where"]]})
        if request.url.params.get("f") == "arrow":
            return httpx.Response(200, content=arrow_bytes, headers={"content-type": "application/vnd.apache.arrow.stream"})
        return httpx.Response(200, content=parquet_bytes, headers={"content-type": "application/vnd.apache.parquet"})

    async with AsyncHonuaClient("https://honua.example", transport=httpx.MockTransport(handler)) as client:
        src = client.source(
            SourceDescriptor(
                id="parcels",
                protocol="geoservices-feature-service",
                locator=SourceLocator(service_id="parcels", layer_id=0),
            )
        )
        gdf_arrow = await src.to_geodataframe(Query(where="assessed_value > 0"), source="arrow")
        gdf_parquet = await src.to_geodataframe(source="parquet")

    assert gdf_arrow.crs.to_epsg() == 4326
    assert len(gdf_arrow) == 3
    assert gdf_parquet.crs.to_epsg() == 4326
    assert len(gdf_parquet) == 2


def test_build_columnar_source_call_preserves_bbox_and_rejects_cql() -> None:
    descriptor = SourceDescriptor(
        id="parcels",
        protocol="geoservices-feature-service",
        locator=SourceLocator(service_id="parcels", layer_id=2),
    )

    _, layer_id, where, bbox_opts = build_columnar_source_call(
        descriptor,
        Query(where="assessed_value > 0", bbox=[-158.0, 21.2, -157.7, 21.4]),
        {"limit": 50},
    )
    assert layer_id == 2
    assert where == "assessed_value > 0"
    bbox_extra = bbox_opts["extra_params"]
    assert json.loads(bbox_extra["geometry"]) == {
        "xmin": -158.0,
        "ymin": 21.2,
        "xmax": -157.7,
        "ymax": 21.4,
        "spatialReference": {"wkid": 4326},
    }
    assert bbox_extra["geometryType"] == "esriGeometryEnvelope"
    assert bbox_extra["spatialRel"] == "esriSpatialRelIntersects"
    assert bbox_extra["inSR"] == 4326
    assert bbox_opts["limit"] == 50

    with pytest.raises(HonuaCapabilityNotSupportedError, match="cql_filter"):
        build_columnar_source_call(descriptor, Query(cql_filter="zone = 'R1'"), {})


def test_build_columnar_source_call_preserves_spatial_filter_and_aggregation() -> None:
    descriptor = SourceDescriptor(
        id="parcels",
        protocol="geoservices-feature-service",
        locator=SourceLocator(service_id="parcels", layer_id=2),
    )
    _, _, _, spatial_opts = build_columnar_source_call(
        descriptor,
        Query(
            spatial_filter={
                "geometry": {"type": "Point", "coordinates": [-157.85, 21.3]},
                "relationship": "within-distance",
                "distance": 500,
                "units": "meters",
            },
            aggregation={
                "out_statistics": [
                    {"statistic_type": "sum", "on_statistic_field": "assessed_value", "out_statistic_field_name": "total"}
                ],
                "group_by": ["zone"],
            },
        ),
        {},
    )
    spatial_extra = spatial_opts["extra_params"]
    assert spatial_extra["geometryType"] == "esriGeometryPoint"
    assert spatial_extra["spatialRel"] == "esriSpatialRelIntersects"
    assert spatial_extra["distance"] == 500
    assert spatial_extra["units"] == "esriSRUnit_Meter"
    assert json.loads(spatial_extra["outStatistics"]) == [
        {"statisticType": "sum", "onStatisticField": "assessed_value", "outStatisticFieldName": "total"}
    ]
    assert spatial_extra["groupByFieldsForStatistics"] == "zone"


def test_source_to_geodataframe_columnar_sends_bbox_query_params() -> None:
    pytest.importorskip("pyarrow")
    pytest.importorskip("geopandas")

    arrow_bytes = ARROW_FIXTURE.read_bytes()
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        if request.url.params.get("returnCountOnly") == "true":
            return httpx.Response(200, json={"count": 3})
        return httpx.Response(200, content=arrow_bytes, headers={"content-type": "application/vnd.apache.arrow.stream"})

    with HonuaClient("https://honua.example", transport=httpx.MockTransport(handler)) as client:
        src = client.source(
            SourceDescriptor(
                id="parcels",
                protocol="geoservices-feature-service",
                locator=SourceLocator(service_id="parcels", layer_id=0),
            )
        )
        gdf = src.to_geodataframe(Query(bbox=[-158.0, 21.2, -157.7, 21.4]), source="arrow")

    assert len(gdf) == 3
    assert captured[0].url.params["f"] == "arrow"
    assert captured[0].url.params["geometryType"] == "esriGeometryEnvelope"
    assert captured[0].url.params["spatialRel"] == "esriSpatialRelIntersects"
    assert captured[0].url.params["inSR"] == "4326"
    assert json.loads(captured[0].url.params["geometry"])["xmin"] == -158.0


def test_sparse_attributes_null_geometry_and_nullable_ids_survive_columnar_roundtrip() -> None:
    pytest.importorskip("pyarrow")
    pytest.importorskip("geopandas")
    from honua_sdk import QueryFeature
    from honua_sdk.arrow import result_to_arrow
    from honua_sdk.geopandas import arrow_to_geodataframe

    object_id = 9_007_199_254_740_993
    features = (QueryFeature(id=None, properties={}), QueryFeature(id=object_id, properties={"label": "West"}))
    result = Result(features=features, query=Query(), raw={"spatialReference": {"wkid": 102100}})
    table = result_to_arrow(result)
    assert table["label"].to_pylist() == [None, "West"]
    assert table["id"].to_pylist() == [None, object_id]
    assert table["geometry"].to_pylist() == [None, None]
    frame = arrow_to_geodataframe(table)
    assert int(frame["id"][1]) == object_id
    assert frame.geometry.isna().all()
    assert frame.crs.to_epsg() == 3857


def test_geometry_only_arrow_projection_keeps_rows_and_response_crs() -> None:
    pytest.importorskip("pyarrow")
    pytest.importorskip("geopandas")
    from honua_sdk import QueryFeature
    from honua_sdk.arrow import result_to_arrow
    from honua_sdk.geopandas import arrow_to_geodataframe

    point = {"type": "Point", "coordinates": [123, 456]}
    result = Result(
        features=(QueryFeature(id=None, properties={}, geometry=point), QueryFeature(id=None, properties={})),
        query=Query(crs=4326),
        raw={"spatialReference": {"wkid": 3857}},
    )
    table = result_to_arrow(result)
    assert table.column_names == ["geometry"]
    frame = arrow_to_geodataframe(table)
    assert frame.geometry[0].x == 123 and frame.geometry[1] is None
    assert frame.crs.to_epsg() == 3857


def test_geoparquet_v2_geo_metadata_and_native_extension_types() -> None:
    import io

    pa = pytest.importorskip("pyarrow")
    pq = pytest.importorskip("pyarrow.parquet")
    gpd = pytest.importorskip("geopandas")
    shapely = pytest.importorskip("shapely")
    from shapely.geometry import Point

    from honua_sdk.geopandas import arrow_to_geodataframe, parquet_to_geodataframe

    pt_wkb = shapely.to_wkb(Point(-157.85, 21.30))

    # 1) GeoParquet 2.0.0 with explicit geo schema metadata (omitted CRS -> OGC:CRS84 / EPSG:4326)
    v2_geo_meta = {
        "version": "2.0.0",
        "primary_column": "geom",
        "columns": {"geom": {"encoding": "WKB", "geometry_types": ["Point"]}},
    }
    v2_table = pa.table(
        [pa.array([1], type=pa.int64()), pa.array([pt_wkb], type=pa.binary())],
        schema=pa.schema(
            [pa.field("id", pa.int64()), pa.field("geom", pa.binary())],
            metadata={b"geo": json.dumps(v2_geo_meta).encode("utf-8")},
        ),
    )
    buf_v2 = io.BytesIO()
    pq.write_table(v2_table, buf_v2)
    gdf_v2 = parquet_to_geodataframe(buf_v2.getvalue())
    assert isinstance(gdf_v2, gpd.GeoDataFrame)
    assert gdf_v2.geometry.name == "geom"
    assert gdf_v2.crs.to_epsg() == 4326
    assert gdf_v2.geometry.iloc[0].geom_type == "Point"

    # 2) Native Parquet extension types (parquet.geometry, parquet.geography, arrow.parquet.geometry)
    #    with NO 'geo' schema metadata at all
    for ext_name, ext_meta, expected_epsg in (
        (b"parquet.geometry", json.dumps({"crs": "EPSG:3857"}).encode("utf-8"), 3857),
        (b"parquet.geography", json.dumps({"algorithm": "spherical"}).encode("utf-8"), 4326),
        (
            b"arrow.parquet.geometry",
            json.dumps({"crs": json.dumps({"id": {"authority": "EPSG", "code": 3857}})}).encode("utf-8"),
            3857,
        ),
    ):
        native_schema = pa.schema(
            [
                pa.field("id", pa.int64()),
                pa.field(
                    "location",
                    pa.binary(),
                    metadata={
                        b"ARROW:extension:name": ext_name,
                        b"ARROW:extension:metadata": ext_meta,
                    },
                ),
            ]
        )
        native_table = pa.table(
            [pa.array([7], type=pa.int64()), pa.array([pt_wkb], type=pa.binary())],
            schema=native_schema,
        )
        assert native_table.schema.metadata is None
        gdf_native = arrow_to_geodataframe(native_table)
        assert gdf_native.geometry.name == "location"
        assert gdf_native.crs is not None
        assert gdf_native.crs.to_epsg() == expected_epsg
        assert gdf_native.geometry.iloc[0].geom_type == "Point"


def test_geoparquet_v2_native_parquet_logical_geometry_without_geo_metadata() -> None:
    import io

    pa = pytest.importorskip("pyarrow")
    pq = pytest.importorskip("pyarrow.parquet")
    pytest.importorskip("geopandas")
    shapely = pytest.importorskip("shapely")
    from shapely.geometry import Point

    from honua_sdk.geopandas import parquet_to_geodataframe

    class _WkbGeometryExt(pa.ExtensionType):  # type: ignore[misc]
        def __init__(self, metadata_json: str) -> None:
            self._metadata_json = metadata_json
            super().__init__(pa.binary(), "geoarrow.wkb")

        def __arrow_ext_serialize__(self) -> bytes:
            return self._metadata_json.encode("utf-8")

        @classmethod
        def __arrow_ext_deserialize__(cls, _storage_type: Any, serialized: bytes) -> _WkbGeometryExt:
            return cls(serialized.decode("utf-8"))

    ext_type = _WkbGeometryExt(json.dumps({"crs": "EPSG:3857"}))
    wkb_bytes = shapely.to_wkb(Point(1000.0, 2000.0))
    geom_arr = pa.ExtensionArray.from_storage(ext_type, pa.array([wkb_bytes], type=pa.binary()))
    source_table = pa.table({"id": pa.array([1], type=pa.int64()), "shape": geom_arr})

    # Write with store_schema=False so the Parquet file carries ONLY the native Parquet
    # GEOMETRY logical type — zero 'geo' metadata and zero 'ARROW:schema' metadata.
    buf = io.BytesIO()
    pq.write_table(source_table, buf, store_schema=False)
    raw_parquet = buf.getvalue()

    pf = pq.ParquetFile(io.BytesIO(raw_parquet))
    if getattr(pf.schema.column(1).logical_type, "type", None) != "GEOMETRY":
        pytest.skip("Installed PyArrow does not write Parquet-native GEOMETRY logical types")
    assert pf.metadata.metadata is None

    decoded_table = decode_parquet(raw_parquet)
    shape_meta = decoded_table.schema.field("shape").metadata
    assert shape_meta is not None
    assert shape_meta[b"ARROW:extension:name"] == b"parquet.geometry"

    gdf = parquet_to_geodataframe(raw_parquet)
    assert gdf.geometry.name == "shape"
    assert gdf.crs is not None
    assert gdf.crs.to_epsg() == 3857
    assert gdf.geometry.iloc[0].geom_type == "Point"
