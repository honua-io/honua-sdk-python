"""An edit writes a decimal exactly, or says that it cannot."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

import httpx
import pytest

from honua_sdk import HonuaClient
from honua_sdk._edit_features import encode_with_ids
from honua_sdk.errors import HonuaInvalidFeatureError

geopandas = pytest.importorskip("geopandas")

_LONG = Decimal("12345678901234567.1234567891")


def _frame(amount: Decimal) -> Any:
    from shapely.geometry import Point

    return geopandas.GeoDataFrame({"OBJECTID": [1], "amount": [amount]}, geometry=[Point(1, 2)], crs="EPSG:4326")


def _features(amount: Decimal) -> list[dict[str, Any]]:
    return [{"attributes": {"OBJECTID": 1, "amount": amount}}]


def test_a_frame_keeps_every_digit_for_an_edit_over_grpc() -> None:
    [(feature, object_id)] = encode_with_ids(_frame(_LONG))

    assert (feature["attributes"]["amount"], object_id) == (_LONG, 1)


@pytest.mark.parametrize("features_with", [_frame, _features], ids=["frame", "features"])
@pytest.mark.parametrize(
    ("amount", "number"), [("0.1", 0.1), ("12.50", 12.5), ("9007199254740993", 9007199254740993), ("1E+25", 1e25)]
)
def test_an_edit_over_http_sends_a_decimal_as_a_number(features_with: Any, amount: str, number: float) -> None:
    sent: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={"updateResults": [{"objectId": 1, "success": True}]})

    with HonuaClient("https://data.example.test", transport=httpx.MockTransport(answer)) as client:
        client.apply_edits("parcels", 0, updates=features_with(Decimal(amount)))
    assert json.loads(sent[0].content)["updates"][0]["attributes"]["amount"] == number


@pytest.mark.parametrize("features_with", [_frame, _features], ids=["frame", "features"])
@pytest.mark.parametrize("amount", [_LONG, Decimal("79228162514264337593543950335"), Decimal("Infinity")], ids=str)
def test_an_edit_over_http_does_not_round_a_decimal(features_with: Any, amount: Decimal) -> None:
    with (
        HonuaClient("https://data.example.test") as client,
        pytest.raises(HonuaInvalidFeatureError, match="'amount' does not fit a JSON number"),
    ):
        client.apply_edits("parcels", 0, updates=features_with(amount))
