"""The ids a caller gives, in any shape, select exactly those rows or are refused."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from honua_sdk import HonuaClient, Query

SHAPES = [
    ({3, 12}, {3, 12}),
    (frozenset({3, 12}), {3, 12}),
    ({3: "a", 12: "b"}.keys(), {3, 12}),
    ([3, "12"], {3, 12}),
    ((3.0, 12), {3, 12}),
    ("12", {12}),
    ("3,12", {3, 12}),
    (" 3 , 12 ", {3, 12}),
    (12, {12}),
]


@pytest.mark.parametrize(("ids", "expected"), SHAPES)
def test_every_shape_of_ids_reaches_the_server(ids: Any, expected: set[int]) -> None:
    sent: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={"objectIdFieldName": "OBJECTID", "features": []})

    with HonuaClient("https://example.test", transport=httpx.MockTransport(respond)) as client:
        source = client.layer("roads", 0)
        source.query({"ids": ids})
        source.query(Query(ids=ids))
        source.query(ids=ids)
    selections = [{int(item) for item in request.url.params["objectIds"].split(",")} for request in sent]
    assert selections == [expected] * 3


@pytest.mark.parametrize("ids", [(item for item in (3, 12)), iter([3, 12])])
def test_ids_are_read_once_from_an_iterator(ids: Any) -> None:
    assert Query.from_dict({"ids": ids}).ids == (3, 12)


@pytest.mark.parametrize("ids", [set(), [], ()])
def test_empty_ids_still_select_nothing(ids: Any) -> None:
    assert Query.from_dict({"ids": ids}).ids == ()


def test_absent_ids_select_by_the_other_options() -> None:
    assert Query.from_dict({"ids": None}).ids is None
    assert Query.from_dict({}).ids is None


@pytest.mark.parametrize("ids", ["", "3,", "road-3", b"12", bytearray(b"12"), memoryview(b"12"), {"3": True}, 1.5, [1.5], [True], [None], float("nan")])
def test_ids_that_name_no_row_are_refused(ids: Any) -> None:
    for build in (lambda: Query.from_dict({"ids": ids}), lambda: Query(ids=ids)):
        with pytest.raises(ValueError, match="ids"):
            build()
