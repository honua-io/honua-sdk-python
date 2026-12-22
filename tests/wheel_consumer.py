"""Offline consumer check. Run in a clean environment with python -I."""

import sys
from importlib.util import find_spec
from pathlib import Path

import httpx

import honua_admin
import honua_gp
import honua_sdk
from honua_sdk.arrow import arrow_to_duckdb, arrow_to_polars, ensure_pyarrow, result_to_arrow

BASE_URL = "https://example.test"
OBJECT_ID = 9_007_199_254_740_993


def check_packages() -> None:
    for package in (honua_sdk, honua_admin, honua_gp):
        module = Path(package.__file__).resolve()
        assert module.is_relative_to(Path(sys.prefix).resolve()), module
        assert module.with_name("py.typed").is_file(), module
        print(package.__name__, package.__version__, module)


def check_clients() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/parks/FeatureServer/0/query"):
            features = [{"attributes": {"OBJECTID": OBJECT_ID}}]
            return httpx.Response(200, json={"objectIdFieldName": "OBJECTID", "features": features})
        assert request.url.path.endswith("/services/"), request.url.path
        return httpx.Response(200, json={"success": True, "data": {"items": [], "totalCount": 0}})

    with honua_sdk.HonuaClient(BASE_URL, transport=httpx.MockTransport(handler)) as client:
        rows = client.layer("parks", 0).query_all(limit=1)
        assert [row.id for row in rows] == [OBJECT_ID]
    with honua_admin.HonuaAdminClient(BASE_URL, transport=httpx.MockTransport(handler)) as admin:
        assert admin.list_services() == []
    assert honua_gp.RasterReference.from_layer_id("terrain").to_inputs() == {"layerId": "terrain"}


def check_minimal() -> None:
    for extra in ("grpc", "pyarrow", "polars", "duckdb", "geopandas", "shapely"):
        assert find_spec(extra) is None, extra
    try:
        ensure_pyarrow()
    except ImportError as exc:
        assert "honua-sdk[arrow]" in str(exc)
    else:
        raise AssertionError("missing optional dependency did not raise an installation hint")


def check_extras() -> None:
    from honua_sdk.geopandas import arrow_to_geodataframe, result_to_geodataframe
    from honua_sdk.grpc import QueryFeaturesRequest

    request = QueryFeaturesRequest(service_id="parks", layer_id=0)
    assert request.service_id == "parks"
    point = {"type": "Point", "coordinates": [100, 200]}
    features = (
        honua_sdk.QueryFeature(id=OBJECT_ID, properties={"ref": OBJECT_ID}, geometry=point),
        honua_sdk.QueryFeature(id=OBJECT_ID + 1, properties={"ref": None, "name": "West"}),
    )
    result = honua_sdk.Result(features=features, raw={"spatialReference": {"wkid": 3857}})
    table = result_to_arrow(result)
    polars = arrow_to_polars(table)
    assert polars["name"].to_list() == [None, "West"]
    assert polars["ref"].to_list() == [OBJECT_ID, None]
    assert polars["geometry"].to_list() == table["geometry"].to_pylist()
    relation = arrow_to_duckdb(table)
    assert relation.project("ref").fetchall() == [(OBJECT_ID,), (None,)]
    for frame in (result_to_geodataframe(result), arrow_to_geodataframe(table)):
        assert frame.crs.to_epsg() == 3857
        assert int(frame["ref"][0]) == OBJECT_ID
        assert frame.geometry[0].x == 100 and frame.geometry[1] is None


if __name__ == "__main__":
    check_packages()
    check_clients()
    {"minimal": check_minimal, "extras": check_extras}[sys.argv[1]]()
