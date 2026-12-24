"""An edit writes dates, times and library numbers, and names a value that JSON cannot hold."""

from __future__ import annotations

import inspect
import json
from datetime import UTC, date, datetime, time
from typing import Any
from uuid import UUID

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, Feature, HonuaClient
from honua_sdk.errors import HonuaInvalidFeatureError

pytestmark = pytest.mark.anyio
_UUID = "4be3fe2e-1f43-4d47-9d19-7d4ef6c5c2f1"


async def _added(client_type: Any, feature: Any) -> dict[str, Any]:
    sent: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={"addResults": [{"objectId": 1, "success": True}]})

    client = client_type("https://data.example.test", transport=httpx.MockTransport(answer))
    outcome = client.apply_edits("parcels", 0, adds=[feature])
    if inspect.isawaitable(outcome):
        await outcome
    attributes: dict[str, Any] = json.loads(sent[0].content)["adds"][0]["attributes"]
    return attributes


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
@pytest.mark.parametrize(
    ("value", "written"),
    [
        (datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC), "2026-01-02T03:04:05+00:00"),
        (datetime(2026, 1, 2, 3, 4, 5), "2026-01-02T03:04:05"),
        (date(2026, 1, 2), "2026-01-02"),
        (time(3, 4), "03:04:00"),
        (UUID(_UUID), _UUID),
        (True, True),
        ({"nested": [1, None]}, {"nested": [1, None]}),
    ],
    ids=str,
)
async def test_a_value_reaches_the_server_unchanged(client_type: Any, value: Any, written: Any) -> None:
    assert await _added(client_type, {"attributes": {"seen": value}}) == {"seen": written}


@pytest.mark.parametrize(
    "feature",
    [
        {"type": "Feature", "properties": {"seen": date(2026, 1, 2)}, "geometry": None},
        Feature(attributes={"seen": date(2026, 1, 2)}),
    ],
    ids=["GeoJSON", "Feature"],
)
async def test_every_shape_of_a_feature_can_hold_a_date(feature: Any) -> None:
    assert await _added(HonuaClient, feature) == {"seen": "2026-01-02"}


async def test_the_scalars_of_an_array_library_are_plain_values() -> None:
    numpy, pandas = pytest.importorskip("numpy"), pytest.importorskip("pandas")
    values = {"count": numpy.int64(5), "open": numpy.bool_(True), "missing": pandas.NaT, "unknown": pandas.NA}

    assert await _added(HonuaClient, {"attributes": values}) == {"count": 5, "open": True, "missing": None, "unknown": None}


@pytest.mark.parametrize(
    ("moment", "unit", "written"),
    [
        ("2026-01-02T03:04:05", "ns", "2026-01-02T03:04:05"),
        ("2026-01-02T03:04:05.000000001", "ns", "2026-01-02T03:04:05.000000001"),
        ("2026-01-02T03:04:05", "s", "2026-01-02T03:04:05"),
        ("2026-01-02", "D", "2026-01-02"),
        ("20000-01-01", "s", "20000-01-01T00:00:00"),
        ("NaT", "ns", None),
    ],
)
async def test_a_time_of_an_array_library_is_text(moment: str, unit: str, written: str | None) -> None:
    numpy = pytest.importorskip("numpy")

    assert await _added(HonuaClient, {"attributes": {"seen": numpy.datetime64(moment, unit)}}) == {"seen": written}


async def test_a_duration_of_an_array_library_is_refused() -> None:
    numpy = pytest.importorskip("numpy")

    with pytest.raises(HonuaInvalidFeatureError, match="'seen' does not fit JSON"):
        await _added(HonuaClient, {"attributes": {"seen": numpy.timedelta64(5, "ns")}})


@pytest.mark.parametrize("value", [b"x", {1}, float("nan"), object(), {"when": date(2026, 1, 2)}], ids=lambda value: type(value).__name__)
async def test_a_value_that_json_cannot_hold_is_named(value: Any) -> None:
    with pytest.raises(HonuaInvalidFeatureError, match="'seen' does not fit JSON"):
        await _added(HonuaClient, {"attributes": {"seen": value}})
