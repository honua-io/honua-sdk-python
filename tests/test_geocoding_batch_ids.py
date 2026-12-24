"""Every result of a batch belongs to the input that it is reported for, or the whole answer is refused."""

from __future__ import annotations

import inspect
import json
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from honua_sdk.async_geocoding import AsyncHonuaGeocodingClient, BatchGeocodeRecord
from honua_sdk.errors import HonuaError, HonuaInvalidArgumentError, HonuaResponseError
from honua_sdk.geocoding import HonuaGeocodingClient

pytestmark = pytest.mark.anyio

_ADDRESSES = ["1 First St", "2 Second St", "3 Third St"]
_CLIENTS = [HonuaGeocodingClient, AsyncHonuaGeocodingClient]
_Numbering = Callable[[int, int], int | None]


def _by_object_id(position: int, object_id: int) -> int:
    del position
    return object_id


def _from_zero(position: int, object_id: int) -> int:
    del object_id
    return position


def _without_ids(position: int, object_id: int) -> None:
    del position, object_id


class _Geocoder:
    """Finds each address at an x that is its house number."""

    def __init__(self, numbering: _Numbering, change: Callable[[list[Any]], list[Any]] = list) -> None:
        self._numbering = numbering
        self._change = change
        self.requests = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests += 1
        records = json.loads(parse_qs(request.content.decode())["addresses"][0])["records"]
        rows = [self._result(position, record["attributes"]) for position, record in enumerate(records)]
        return httpx.Response(200, json={"locations": self._change(rows)})

    def _result(self, position: int, sent: dict[str, Any]) -> dict[str, Any]:
        result_id = self._numbering(position, sent["OBJECTID"])
        house_number = float(sent["SingleLine"].split()[0])
        result = {"address": sent["SingleLine"].upper(), "location": {"x": house_number, "y": 0.0}, "score": 100}
        return result if result_id is None else {**result, "resultId": result_id}


async def _geocode(client_type: Any, server: _Geocoder, addresses: Any) -> Any:
    client = client_type("https://geo.example.test", transport=httpx.MockTransport(server))
    outcome = client.batch_geocode(addresses)
    return await outcome if inspect.isawaitable(outcome) else outcome


def _records(*object_ids: int) -> list[BatchGeocodeRecord]:
    return [
        BatchGeocodeRecord(object_id=object_id, single_line=address)
        for object_id, address in zip(object_ids, _ADDRESSES, strict=True)
    ]


def _house_numbers(result: Any) -> list[tuple[str, float | None]]:
    return [(location.input_address, location.longitude) for location in result.locations]


_EACH_AT_ITS_OWN = [("1 First St", 1.0), ("2 Second St", 2.0), ("3 Third St", 3.0)]


@pytest.mark.parametrize("client_type", _CLIENTS)
@pytest.mark.parametrize("addresses", [_ADDRESSES, _records(30, 10, 20), _records(0, 1, 2)], ids=["text", "ids", "from 0"])
@pytest.mark.parametrize("change", [list, lambda rows: rows[::-1]], ids=["in order", "reversed"])
async def test_results_numbered_by_object_id_reach_their_inputs(client_type: Any, addresses: Any, change: Any) -> None:
    result = await _geocode(client_type, _Geocoder(_by_object_id, change), addresses)

    assert _house_numbers(result) == _EACH_AT_ITS_OWN


@pytest.mark.parametrize("client_type", _CLIENTS)
@pytest.mark.parametrize("addresses", [_ADDRESSES, _ADDRESSES[:1], _records(2, 1, 5)], ids=["text", "one", "ids"])
async def test_results_numbered_from_zero_are_refused(client_type: Any, addresses: Any) -> None:
    with pytest.raises(HonuaResponseError, match="has the id 0, which no input was sent with") as refused:
        await _geocode(client_type, _Geocoder(_from_zero), addresses)

    assert isinstance(refused.value.body, dict)


async def test_ids_that_equal_the_positions_are_right_under_both_numbering_rules() -> None:
    result = await _geocode(HonuaGeocodingClient, _Geocoder(_from_zero), _records(0, 1, 2))

    assert _house_numbers(result) == _EACH_AT_ITS_OWN


@pytest.mark.parametrize("client_type", _CLIENTS)
async def test_ids_that_read_as_other_positions_are_refused_before_the_request(client_type: Any) -> None:
    server = _Geocoder(_from_zero)

    with pytest.raises(HonuaInvalidArgumentError, match="object_id"):
        await _geocode(client_type, server, _records(2, 0, 1))

    assert server.requests == 0


@pytest.mark.parametrize("addresses", [_ADDRESSES, _records(30, 10, 20)], ids=["text", "ids"])
async def test_results_without_ids_count_by_position_when_none_is_missing(addresses: Any) -> None:
    result = await _geocode(HonuaGeocodingClient, _Geocoder(_without_ids), addresses)

    assert _house_numbers(result) == _EACH_AT_ITS_OWN


async def test_a_missing_result_is_unmatched_when_the_other_ids_are_no_positions() -> None:
    result = await _geocode(HonuaGeocodingClient, _Geocoder(_by_object_id, lambda rows: rows[:2]), _records(30, 10, 20))

    assert _house_numbers(result) == [*_EACH_AT_ITS_OWN[:2], ("3 Third St", None)]


@pytest.mark.parametrize(
    ("numbering", "change", "reason"),
    [
        (_without_ids, lambda rows: rows[1:], "has no id"),
        (_by_object_id, lambda rows: [rows[0], rows[1], rows[1]], "Two batch geocoding results have the id 2"),
        (_from_zero, lambda rows: rows[1:], "the ids of the others may be positions"),
        (_from_zero, lambda rows: [None, *rows[1:]], "the ids of the others may be positions"),
        (lambda position, object_id: object_id + 100, list, "has the id 101"),
    ],
    ids=["no id and one missing", "the same id twice", "from zero and the first missing", "from zero and the first null", "an unknown id"],
)
async def test_an_answer_that_does_not_name_its_inputs_is_refused(numbering: Any, change: Any, reason: str) -> None:
    with pytest.raises(HonuaError, match=reason):
        await _geocode(HonuaGeocodingClient, _Geocoder(numbering, change), _ADDRESSES)
