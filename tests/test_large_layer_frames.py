"""Table and frame readers return every row of a layer that spans many pages."""

from __future__ import annotations

import io
import json
import struct
from collections.abc import AsyncIterator, Callable, Iterator, Mapping
from typing import Any

import httpx
import pytest

from _large_layer import ALL_IDS, LargeLayer

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaError
from honua_sdk._arrow_join import join_pages

pa = pytest.importorskip("pyarrow")
pytest.importorskip("pyarrow.parquet")

pytestmark = pytest.mark.anyio

SERVER_PAGE_LIMIT = 700
TableOfIds = Callable[[list[int]], Any]


def _geo_metadata(geometry_types: list[str], crs_code: int) -> bytes:
    crs = {"type": "GeographicCRS", "id": {"authority": "EPSG", "code": crs_code}}
    column = {"encoding": "WKB", "geometry_types": geometry_types, "crs": crs}
    return json.dumps({"version": "1.1.0", "primary_column": "geometry", "columns": {"geometry": column}}).encode()


def parcel_table(object_ids: list[int], *, crs_code: int = 4326, id_type: Any = None) -> Any:
    """Describe the geometry types seen on this page only, as a server does."""
    points = [struct.pack("<BIdd", 1, 1, object_id / 1000, 20.0) for object_id in object_ids]
    extension = json.dumps({"crs": f"EPSG:{crs_code}", "crs_type": "authority_code"}).encode()
    geometry = pa.field(
        "geometry",
        pa.binary(),
        metadata={b"ARROW:extension:name": b"geoarrow.wkb", b"ARROW:extension:metadata": extension},
    )
    schema = pa.schema(
        [pa.field("objectid", id_type or pa.int64()), geometry],
        metadata={b"geo": _geo_metadata(["Point"] if object_ids else [], crs_code)},
    )
    return pa.table([object_ids, points], schema=schema)


class ColumnarLayer(LargeLayer):
    def __init__(self, table_of: TableOfIds = parcel_table, *, row_count: int = len(ALL_IDS)) -> None:
        super().__init__(row_count=row_count, max_record_count=SERVER_PAGE_LIMIT)
        self.table_of = table_of
        self.formats: set[str] = set()

    def handle(self, request: httpx.Request) -> httpx.Response:
        params = request.url.params
        self.formats.add(params["f"])
        if params.get("returnCountOnly") == "true" or params["f"] == "json":
            return super().handle(request)
        self.page_requests += 1
        start = min(int(params.get("resultOffset", 0)), self.row_count)
        requested = int(params.get("resultRecordCount", self.max_record_count))
        stop = min(start + min(requested, self.max_record_count), self.row_count)
        return httpx.Response(200, content=_encode(self.table_of(list(range(start + 1, stop + 1))), params["f"]))


def _encode(table: Any, response_format: str) -> bytes:
    buffer = io.BytesIO()
    if response_format == "parquet":
        import pyarrow.parquet as pq

        pq.write_table(table, buffer)
    else:
        with pa.ipc.new_stream(buffer, table.schema) as writer:
            writer.write_table(table)
    return buffer.getvalue()


@pytest.fixture
def layer() -> ColumnarLayer:
    return ColumnarLayer()


@pytest.fixture
def source(layer: ColumnarLayer) -> Iterator[Any]:
    with HonuaClient("https://example.test", transport=httpx.MockTransport(layer.handle)) as client:
        yield client.layer("parcels", 0)


@pytest.fixture
async def async_source(layer: ColumnarLayer) -> AsyncIterator[Any]:
    transport = httpx.MockTransport(layer.handle_async)
    async with AsyncHonuaClient("https://example.test", transport=transport) as client:
        yield client.layer("parcels", 0)


def _duckdb_ids(relation: Any) -> list[int]:
    return [row[0] for row in relation.project("objectid").fetchall()]


READERS: Mapping[str, tuple[str, dict[str, Any], tuple[str, ...], Callable[[Any], list[int]]]] = {
    "arrow": ("to_arrow", {}, (), lambda table: table["objectid"].to_pylist()),
    "polars": ("to_polars", {}, ("polars",), lambda frame: frame["objectid"].to_list()),
    "duckdb": ("to_duckdb", {}, ("duckdb",), _duckdb_ids),
    **{
        f"geodataframe-{mode}": (
            "to_geodataframe",
            {"format": mode},
            ("geopandas",),
            lambda frame: [int(value) for value in frame["objectid"]],
        )
        for mode in ("auto", "arrow", "parquet")
    },
}


@pytest.mark.parametrize("reader", READERS)
async def test_reader_returns_every_row(reader: str, source: Any, async_source: Any, layer: ColumnarLayer) -> None:
    method, options, modules, ids_of = READERS[reader]
    for module in modules:
        pytest.importorskip(module)
    ids = ids_of(getattr(source, method)(**options))
    async_ids = ids_of(await getattr(async_source, method)(**options))
    assert (len(set(ids)), len(set(async_ids))) == (12_000, 12_000)
    assert ids == async_ids == ALL_IDS
    assert layer.formats == {"parquet" if reader.endswith("parquet") else "arrow", "json"}
    window = {**options, "offset": 100, "limit": 1500}
    assert ids_of(getattr(source, method)(**window)) == ALL_IDS[100:1600]
    assert ids_of(await getattr(async_source, method)(**window)) == ALL_IDS[100:1600]


@pytest.mark.parametrize("mode", ["arrow", "parquet"])
def test_joined_pages_keep_geometry_and_crs(mode: str, source: Any) -> None:
    pytest.importorskip("geopandas")
    frame = source.to_geodataframe(format=mode)
    assert frame.crs.to_epsg() == 4326
    assert (frame.geometry.iloc[0].x, frame.geometry.iloc[-1].x) == (0.001, 12.0)


async def test_no_rows_keep_the_layer_schema(source: Any, async_source: Any, layer: ColumnarLayer) -> None:
    schema = parcel_table([1]).schema
    for limited in (source.to_arrow(limit=0), await async_source.to_arrow(limit=0)):
        assert (limited.num_rows, limited.schema) == (0, schema)
    layer.row_count = 0
    for empty in (source.to_arrow(), await async_source.to_arrow()):
        assert (empty.num_rows, empty.schema.names) == (0, schema.names)


def _first_page(object_ids: list[int]) -> bool:
    return object_ids[:1] == [1]


def _with_page_only_columns(object_ids: list[int]) -> Any:
    table = parcel_table(object_ids)
    if _first_page(object_ids):
        return table.append_column("note", pa.nulls(len(object_ids)))
    return table.append_column("note", pa.array([f"n{oid}" for oid in object_ids])).append_column(
        "late", pa.array(object_ids)
    )


def test_columns_a_page_leaves_out_are_null_for_its_rows() -> None:
    layer = ColumnarLayer(_with_page_only_columns, row_count=1000)
    with HonuaClient("https://example.test", transport=httpx.MockTransport(layer.handle)) as client:
        table = client.layer("parcels", 0).to_arrow()
    assert table["note"].to_pylist() == [None] * 700 + [f"n{oid}" for oid in range(701, 1001)]
    assert table["late"].to_pylist() == [None] * 700 + list(range(701, 1001))


@pytest.mark.parametrize(
    ("table_of", "message"),
    [
        pytest.param(
            lambda ids: parcel_table(ids, id_type=pa.int64() if _first_page(ids) else pa.int32()),
            "objectid",
            id="column-type",
        ),
        pytest.param(
            lambda ids: parcel_table(ids, crs_code=4326 if _first_page(ids) else 3857), "geometry", id="geometry-crs"
        ),
    ],
)
@pytest.mark.parametrize("mode", ["arrow", "parquet"])
def test_pages_that_disagree_are_not_joined(table_of: TableOfIds, message: str, mode: str) -> None:
    pytest.importorskip("geopandas")
    layer = ColumnarLayer(table_of, row_count=1000)
    with (
        HonuaClient("https://example.test", transport=httpx.MockTransport(layer.handle)) as client,
        pytest.raises(HonuaError, match=message),
    ):
        client.layer("parcels", 0).to_geodataframe(format=mode)


@pytest.mark.parametrize(
    ("second_page_types", "joined_types"), [(["Polygon"], ["Point", "Polygon"]), ([], [])], ids=["listed", "unknown"]
)
def test_joined_metadata_describes_every_page(second_page_types: list[str], joined_types: list[str]) -> None:
    second = parcel_table([2]).replace_schema_metadata({b"geo": _geo_metadata(second_page_types, 4326)})
    joined = join_pages([parcel_table([1]), second])
    column = json.loads(joined.schema.metadata[b"geo"])["columns"]["geometry"]
    assert column["geometry_types"] == joined_types
    assert column["crs"]["id"]["code"] == 4326
