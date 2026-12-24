"""Read scenarios R01 to R10 and R18: completeness, windows, values, shapes, coordinates and filters."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Callable, Iterable, Mapping
from decimal import Decimal
from typing import Any

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaError
from honua_sdk.errors import HonuaCapabilityNotSupportedError, HonuaIncompleteResultError
from honua_sdk.models import Query

from .environment import Attempt, ScenarioRun, id_hash, sha256_of
from .replica import download_ids
from .sources import (
    GRPC,
    ODATA,
    OGC,
    attributes_of,
    delete_rows,
    id_field,
    inside_box,
    intersects_text,
    open_client,
    open_layer,
    read_all,
    row_id,
    row_ids,
    server_rows,
    where,
    with_ids,
)

NORTH_FIRST_SRID = 3851
SHORT_TIMEOUT_SECONDS = 3.0
CAPPED_ROWS = 1000
SLOW_PAGE_MILLISECONDS = {"default": 200, 100: 10}
#: A gRPC stream has no page size: the server fills its messages as it likes.
SLOW_MESSAGE_MILLISECONDS = 200


def _column_ids(columns: Mapping[str, Iterable[Any]], names: Iterable[str]) -> list[int]:
    by_name = {name.casefold(): name for name in names}
    column = by_name.get("objectid") or by_name["id"]
    return [int(value) for value in columns[column]]


def _arrow_ids(table: Any) -> list[int]:
    return _column_ids({name: table.column(name).to_pylist() for name in table.column_names}, table.column_names)


def _frame_ids(frame: Any) -> list[int]:
    return _column_ids(frame, frame.columns)


READ_PATHS: Mapping[str, tuple[str, Callable[[Any], list[int]]]] = {
    "collect": ("query_all", row_ids),
    "stream": ("stream", row_ids),
    "table": ("to_arrow", _arrow_ids),
    "data-frame": ("to_geodataframe", _frame_ids),
}


async def _read_with_the_async_client(run: ScenarioRun, method: str) -> Any:
    async with AsyncHonuaClient(run.environment.values["proxyUrl"]) as client:
        answer = getattr(open_layer(client, run, run.environment.layer_id("points_50k")), method)()
        return [row async for row in answer] if isinstance(answer, AsyncIterator) else await answer


def read_everything(run: ScenarioRun) -> None:
    method, ids_of = READ_PATHS[run.parameters["readPath"]]
    with open_client(run) as client:
        ids = ids_of(getattr(open_layer(client, run, run.environment.layer_id("points_50k")), method)())
    run.observations.update(rowCount=len(ids), distinctIdCount=len(set(ids)), idsSha256=id_hash(ids))
    if ids_of(asyncio.run(_read_with_the_async_client(run, method))) != ids:
        raise RuntimeError("the asynchronous client read other rows than the synchronous one")


def read_through_a_row_cap(run: ScenarioRun) -> None:
    method, ids_of = READ_PATHS[run.parameters["readPath"]]
    proxy = run.environment.proxy
    proxy.arm("cap", times="until-cleared", match={"path": "/query$"}, rows=CAPPED_ROWS)
    ids: list[int] = []
    refused = False
    with open_client(run) as client:
        try:
            ids = ids_of(getattr(open_layer(client, run, run.environment.layer_id("points_50k")), method)())
        except HonuaError as error:
            refused = True
            run.notes.append(f"{type(error).__name__}: {error}")
    run.observations.update(
        faultWasArmed=bool(proxy.armed("cap")),
        cappedReplyCount=proxy.fired("cap"),
        typedError=refused,
        rowCount=len(ids),
        distinctIdCount=len(set(ids)),
        idsSha256=id_hash(ids),
    )


def read_with_page_size(run: ScenarioRun) -> None:
    page_size = run.parameters["pageSize"]
    if run.parameters["path"] == "offline-download":
        ids = download_ids(run, page_size)
    else:
        with open_client(run) as client:
            source = open_layer(client, run, run.environment.layer_id("points_50k"))
            ids = row_ids(read_all(source, page_size=page_size))
    run.observations.update(rowCount=len(ids), idsSha256=id_hash(ids))


def _slow_stream(run: ScenarioRun, page: dict[str, int], received: list[int]) -> bool:
    pause = SLOW_MESSAGE_MILLISECONDS if run.transport == GRPC else SLOW_PAGE_MILLISECONDS[run.parameters["pageSize"]]
    run.environment.proxy.arm("delay", times="until-cleared", milliseconds=pause)
    started = time.monotonic()
    try:
        with open_client(run, timeout=SHORT_TIMEOUT_SECONDS) as client:
            source = open_layer(client, run, run.environment.layer_id("points_100k"))
            for row in source.stream(**page):
                received.append(row_id(row))
    finally:
        took_longer = time.monotonic() - started > SHORT_TIMEOUT_SECONDS
        run.observations["outlastedTimeout"] = took_longer and run.environment.proxy.fired("delay") > 0
    return False


def _read_past_one_hundred_pages(run: ScenarioRun, received: list[int]) -> bool:
    page_size = run.parameters["pageSize"]
    page = {} if page_size == "default" else {"page_size": page_size}
    if run.parameters["mode"] == "slow-stream":
        return _slow_stream(run, page, received)
    with open_client(run) as client:
        source = open_layer(client, run, run.environment.layer_id("points_100k"))
        if run.parameters["mode"] == "default" and run.transport == GRPC:
            received.extend(row_ids(source.query_all(**page)))
            return False
        limit = {} if run.parameters["mode"] == "default" else {
            "limit": 1000, "order_by": id_field(run.transport)
        }
        result = source.query(**page, **limit)
        received.extend(row_ids(result.features))
        return bool(result.exceeded_transfer_limit)


def read_past_one_hundred_pages(run: ScenarioRun) -> None:
    received: list[int] = []
    finished: list[int] = []
    partial = False
    error_kind = "none"
    run.observations["outlastedTimeout"] = False
    try:
        partial = _read_past_one_hundred_pages(run, received)
        finished = received
    except HonuaIncompleteResultError as error:
        error_kind = "limit"
        run.notes.append(str(error))
    except HonuaError as error:
        error_kind = "other"
        run.notes.append(f"{type(error).__name__}: {error}")
    first, last = run.answer("layers.points_100k.firstId"), run.answer("layers.points_100k.lastId")
    valid = {value for value in received if first <= value <= last}
    run.observations.update(
        rowCount=len(finished),
        distinctIdCount=len(set(finished)),
        idsSha256=id_hash(finished),
        invalidRowCount=len(received) - len(valid),
        errorKind=error_kind,
        reportedPartial=partial,
    )


SUM_OF_AMOUNT = {"statisticType": "sum", "onStatisticField": "amount", "outStatisticFieldName": "amount_sum"}
COUNT_OF_ROWS = {"statisticType": "count", "onStatisticField": "objectid", "outStatisticFieldName": "row_count"}


def _count_from_server(source: Any, options: Mapping[str, Any]) -> int:
    return source.query(Query(aggregation={"return_count_only": True}, **options)).total_count


def _sum_from_server(source: Any, options: Mapping[str, Any]) -> Any:
    rows = source.query(Query(aggregation={"out_statistics": [SUM_OF_AMOUNT]}, **options)).aggregate_rows
    return rows[0]["amount_sum"]


def _groups_from_server(source: Any) -> list[dict[str, Any]]:
    result = source.query(
        Query(
            aggregation={"out_statistics": [COUNT_OF_ROWS, SUM_OF_AMOUNT], "group_by": ["category"]},
            order_by="category",
        )
    )
    return [
        {"category": row["category"], "count": row["row_count"], "amountSum": row["amount_sum"]}
        for row in result.aggregate_rows
    ]


def count_and_aggregate(run: ScenarioRun) -> None:
    condition = where(run.transport, run.answer("queries.group3.where"))
    observed = run.observations
    with open_client(run) as client:
        source = open_layer(client, run, run.environment.layer_id("points_50k"))
        # The counts come first, so that a server that refuses statistics still answers them.
        observed["count"] = _count_from_server(source, {})
        observed["filteredCount"] = _count_from_server(source, condition)
        observed["amountSum"] = _sum_from_server(source, {})
        observed["filteredAmountSum"] = _sum_from_server(source, condition)
        observed["groups"] = _groups_from_server(source)


def windows_and_empty_selections(run: ScenarioRun) -> None:
    environment, observed = run.environment, run.observations
    with open_client(run) as client:
        source = open_layer(client, run, environment.layer_id("points_50k"))
        window = source.query(offset=10, limit=5, order_by=id_field(run.transport))
        observed["windowIds"] = row_ids(window.features)
        observed["limitZeroRowCount"] = len(source.query(limit=0).features)
        environment.proxy.clear_log()
        try:
            open_layer(client, run, environment.layer_id("editable")).apply_edits(deletes=[])
        except HonuaCapabilityNotSupportedError as error:
            run.notes.append(str(error))
        observed["editRequestCount"] = sum(
            entry["method"] in ("PUT", "PATCH", "DELETE") or entry["path"].endswith("/applyEdits")
            for entry in environment.proxy.requests()
        )
        observed["editableRowCount"] = len(server_rows(run, "editable"))
        observed["emptyListRowCount"] = len(read_all(source, ids=[]))


def _shortest_decimal(value: Any) -> str:
    text = format(Decimal(str(value)), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _observe_values(run: ScenarioRun, rows: list[dict[str, Any]], matches: list[dict[str, Any]]) -> None:
    ordered = sorted(rows, key=lambda row: row["id"])
    run.observations.update(
        idsSha256=id_hash(row["id"] for row in rows),
        bigValuesSha256=id_hash(int(row["big_value"]) for row in rows),
        amountsSha256=sha256_of(_shortest_decimal(row["amount"]) for row in ordered),
        matchCount=len(matches),
    )
    if matches:
        run.observations.update(matchedId=str(matches[0]["id"]), matchedValue=str(matches[0]["big_value"]))


def _exported_edge_rows(client: HonuaClient, run: ScenarioRun) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    with run.loading_the_reader():
        import pyarrow.compute as pc

        table = client.query_parquet(run.environment.service, run.environment.layer_id("edge"))
    table = table.rename_columns(["id" if name == "objectid" else name for name in table.column_names])
    table = table.select(["id", "big_value", "amount"])
    matching = table.filter(pc.equal(table["big_value"], int(run.answer("layers.edge.maxInt64"))))
    return table.to_pylist(), matching.to_pylist()


def big_integers_and_decimals(run: ScenarioRun) -> None:
    with open_client(run) as client:
        if run.parameters["source"] == "geoparquet-export":
            rows, matches = _exported_edge_rows(client, run)
        else:
            source = open_layer(client, run, run.environment.layer_id("edge"))
            condition = where(run.transport, f"big_value = {run.answer('layers.edge.maxInt64')}")
            rows, matches = (
                [{**attributes_of(row), "id": row_id(row)} for row in found]
                for found in (read_all(source), read_all(source, **condition))
            )
    _observe_values(run, rows, matches)


def nulls_and_multipart_shapes(run: ScenarioRun) -> None:
    options = {} if run.transport == ODATA else {"crs": 4326}
    with open_client(run) as client:
        rows = read_all(open_layer(client, run, run.environment.layer_id("edge")), **options)
    shapes = [shape for shape in (row.to_shapely() for row in rows) if shape is not None]
    parts = [part for shape in shapes for part in getattr(shape, "geoms", [shape])]
    notes = [attributes_of(row)["note"] for row in rows]
    run.observations.update(
        rowCount=len(rows),
        nullGeometryCount=len(rows) - len(shapes),
        nullNoteCount=notes.count(None),
        emptyNoteCount=notes.count(""),
        partCount=len(parts),
        holeCount=sum(len(part.interiors) for part in parts),
        areaSquareDegrees=sum(shape.area for shape in shapes),
    )


def coordinate_systems(run: ScenarioRun) -> None:
    layer = "zones_north_first" if run.parameters["srid"] == NORTH_FIRST_SRID else "zones_utm"
    samples = run.answer(f"layers.{layer}.samples")
    selection = with_ids(run.transport, [sample["id"] for sample in samples])
    crs = run.parameters["spelling"].replace("{srid}", str(run.parameters["srid"]))
    with open_client(run) as client:
        source = open_layer(client, run, run.environment.layer_id(layer))
        try:
            read_all(source, crs="EPSG:999999", **selection)
            run.observations["unknownCrsTypedError"] = False
        except HonuaError:
            run.observations["unknownCrsTypedError"] = True
        frame = source.to_geodataframe(crs=crs, **selection)
    run.observations["resultSrid"] = frame.crs.to_epsg()
    geometry_by_id = dict(zip(_frame_ids(frame), frame.geometry, strict=True))
    for position, sample in enumerate(samples):
        shape = geometry_by_id[sample["id"]]
        part = next(iter(getattr(shape, "geoms", [shape])))
        run.observations[f"sample{position}Vertices"] = [[x, y] for x, y, *_ in part.exterior.coords[:-1]]


def filters_survive(run: ScenarioRun) -> None:
    environment, observed, transport = run.environment, run.observations, run.transport
    condition = run.answer("queries.group3.where")
    with open_client(run) as client:
        source = open_layer(client, run, environment.layer_id("points_50k"))
        selection = with_ids(transport, run.answer("queries.group3Selection.selectedIds"), condition)
        observed["selectedIds"] = sorted(row_ids(read_all(source, **selection)))
        observed["clearedIdsSha256"] = id_hash(row_ids(read_all(source, **where(transport, condition))))
        view = inside_box(transport, run.answer("queries.group3InView.bbox"), condition)
        observed["viewIdsSha256"] = id_hash(row_ids(read_all(source, **view)))

        filtered = open_layer(client, run, environment.layer_id("points_filtered"))
        observed["visibleIdsSha256"] = id_hash(row_ids(read_all(filtered)))
        hidden = with_ids(transport, [run.answer("layers.points_filtered.hiddenSampleId")])
        observed["hiddenRowCount"] = len(read_all(filtered, **hidden))

        editable_id = environment.layer_id("editable")
        closed = read_all(open_layer(client, run, editable_id), **where(transport, "status = 'closed'"))
        observed["deletedCount"] = delete_rows(client, run, row_ids(closed))
    observed["remainingIdsSha256"] = id_hash(row["objectid"] for row in server_rows(run, "editable"))


def _polygon_options(run: ScenarioRun) -> dict[str, Any]:
    """Return the options of the read, and note where they differ from what a caller would write."""
    geometry = run.answer("queries.polygon1200.geometry")
    if run.transport in (OGC, ODATA):
        condition = where(run.transport, intersects_text(run.transport, geometry["coordinates"][0]))
        if run.transport == ODATA:
            run.notes.append("polygon: read with 800 rows a page, because the server evaluates it anew for every page")
            return {**condition, "page_size": 800}
        return condition
    return {"spatial_filter": {"geometry": geometry, "relationship": "intersects", "inSR": 4326}}


def large_filters(run: ScenarioRun) -> None:
    selection = run.answer("queries.everyTenthId")
    ids = [selection["firstId"] + selection["step"] * position for position in range(selection["inputCount"])]
    untyped = 0
    with open_client(run) as client:
        source = open_layer(client, run, run.environment.layer_id("points_50k"))
        for name, options in (("polygon", _polygon_options(run)), ("idList", with_ids(run.transport, ids))):
            found: list[int] = []
            with Attempt() as attempt:
                found = row_ids(read_all(source, **options))
            if attempt.error is not None:
                untyped += not isinstance(attempt.error, HonuaError)
                run.notes.append(f"{name}: {type(attempt.error).__name__}: {attempt.error}")
            run.observations[f"{name}Count"] = len(found)
            run.observations[f"{name}IdsSha256"] = id_hash(found)
    run.observations["untypedErrorCount"] = untyped


def parsed_json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value
