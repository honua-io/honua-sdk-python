"""Layers published with exact types return the stored decimals and timestamps, as SQL reads them."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import uuid
from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest

from live_layers import GRPC, LiveLayer, open_layer, with_both_clients
from scripts._conformance import ConformanceTarget

pytestmark = [pytest.mark.integration, pytest.mark.conformance]

_DOCKER = shutil.which("docker") or "docker"
_ROWS = """
    (1, 12345678901234567.1234567891, 0.1, '2024-02-29 23:59:59.123456+05:30', '2024-02-29', '23:59:59.5'),
    (2, -0.5, 79228162514264337593543950335, '1969-12-31 00:00:00+00', '1969-12-31', '00:00'),
    (3, 0, -0.0000000000000000000000000001, '9999-12-31 23:59:59.999999+00', '0001-01-01', '12:34:56.789012'),
    (4, NULL, NULL, NULL, NULL, NULL)
"""


def _sql(statement: str) -> str:
    container = os.environ["HONUA_DATABASE_CONTAINER"]
    psql = ["psql", "-U", "postgres", "-d", "honua_compat", "-tA", "-v", "ON_ERROR_STOP=1"]
    return subprocess.run(  # noqa: S603 -- a fixed command against the test database
        [_DOCKER, "exec", "-i", container, *psql],
        input=statement, check=True, capture_output=True, text=True, timeout=60,
    ).stdout


def _admin(target: ConformanceTarget, path: str, body: dict[str, Any] | None = None) -> Any:
    response = httpx.request(
        "GET" if body is None else "POST",
        f"{target.base_url.rstrip('/')}/api/v1/admin/connections/{path}",
        json=body,
        headers={"X-API-Key": target.api_key or ""},
        timeout=60.0,
    )
    response.raise_for_status()
    return response.json()["data"]


@pytest.fixture(scope="module")
def exact_layer(conformance_target: ConformanceTarget) -> Iterator[LiveLayer]:
    table = f"exact_values_{uuid.uuid4().hex[:12]}"
    _sql(
        f"CREATE TABLE {table} (objectid int PRIMARY KEY, amount numeric(28, 10), wide numeric, seen timestamptz, "  # noqa: S608
        "day date, at time, geom geometry(Point, 4326));"
        f"INSERT INTO {table} VALUES {_ROWS};"
        f"UPDATE {table} SET geom = ST_SetSRID(ST_Point(objectid, 1), 4326);"
    )
    (connection, *_) = _admin(conformance_target, "")
    layer = _admin(
        conformance_target,
        f"{connection['connectionId']}/layers",
        {
            "schema": "public", "table": table, "layerName": table, "serviceName": table, "geometryColumn": "geom",
            "primaryKey": "objectid", "srid": 4326, "enabled": True, "exactTypes": True,
        },
    )
    yield LiveLayer(table, layer["serviceLayerIndex"], layer["storageLayerId"])


def _stored_rows(layer: LiveLayer) -> list[dict[str, Any]]:
    columns = "objectid, amount::text, wide::text, seen, day::text, at::text"
    rows = _sql(f"SELECT row_to_json(r) FROM (SELECT {columns} FROM {layer.service_id} ORDER BY objectid) r;")  # noqa: S608
    return [_comparable(json.loads(row)) for row in rows.splitlines()]


def _comparable(row: dict[str, Any]) -> dict[str, Any]:
    """The values of a row as numbers and instants, because SQL writes trailing zeros and offsets of its own choice."""
    numbers = {name: None if row[name] is None else Decimal(row[name]) for name in ("amount", "wide")}
    seen = None if row["seen"] is None else datetime.fromisoformat(row["seen"])
    at = None if row["at"] is None else datetime.fromisoformat(f"2000-01-01T{row['at']}")
    return {**row, **numbers, "seen": seen, "at": at}


@pytest.mark.parametrize("method", ["query", "stream"])
def test_every_exact_value_is_the_stored_one(
    conformance_target: ConformanceTarget, exact_layer: LiveLayer, method: str
) -> None:
    stored = _stored_rows(exact_layer)
    answers = with_both_clients(
        conformance_target, lambda client: getattr(open_layer(client, GRPC, exact_layer), method)()
    )
    for answer in answers:
        rows = sorted(getattr(answer, "features", answer), key=lambda row: int(row.id))
        assert {type(row.properties["amount"]) for row in rows} == {Decimal, type(None)}
        assert [_comparable({**row.properties, "objectid": int(row.id)}) for row in rows] == stored


def test_the_schema_declares_the_exact_types(conformance_target: ConformanceTarget, exact_layer: LiveLayer) -> None:
    for schema in with_both_clients(conformance_target, lambda client: open_layer(client, GRPC, exact_layer).schema()):
        types = {field.name: field.type.value for field in schema.fields}
        assert (types["amount"], types["wide"], types["seen"]) == ("decimal", "decimal", "timestamp_offset")


@pytest.fixture(scope="module")
def editable_date_layer(conformance_target: ConformanceTarget) -> Iterator[LiveLayer]:
    table = f"exact_date_write_{uuid.uuid4().hex[:12]}"
    _sql(
        f"CREATE TABLE {table} (objectid int PRIMARY KEY, day date, geom geometry(Point, 4326));"  # noqa: S608
        f"INSERT INTO {table} VALUES (1, '2024-01-01', ST_SetSRID(ST_Point(0, 0), 4326));"
    )
    (connection, *_) = _admin(conformance_target, "")
    layer = _admin(
        conformance_target,
        f"{connection['connectionId']}/layers",
        {
            "schema": "public", "table": table, "layerName": table, "serviceName": table, "geometryColumn": "geom",
            "primaryKey": "objectid", "srid": 4326, "enabled": True, "exactTypes": True,
            "storageMode": "managed", "capabilities": ["Query", "Create", "Update", "Delete"],
        },
    )
    yield LiveLayer(table, layer["serviceLayerIndex"], layer["storageLayerId"])


def test_iso_date_text_is_stored_in_a_date_column(
    conformance_target: ConformanceTarget, editable_date_layer: LiveLayer
) -> None:
    from honua_sdk import HonuaClient
    from live_layers import GEOSERVICES, client_options

    add = {
        "attributes": {"day": "2024-02-29"},
        "geometry": {"x": 10.0, "y": 1.0, "spatialReference": {"wkid": 4326}},
    }
    with HonuaClient(conformance_target.base_url, **client_options(conformance_target)) as client:
        layer = open_layer(client, GEOSERVICES, editable_date_layer)
        added = layer.apply_edits(adds=[add])
        assert added.all_succeeded, added
        assigned_id = int(added.add_results[0].object_id)
        try:
            (row,) = open_layer(client, GRPC, editable_date_layer).query(ids=[assigned_id]).features
            assert row.properties["day"] == "2024-02-29"
        finally:
            assert layer.apply_edits(deletes=[assigned_id]).all_succeeded
