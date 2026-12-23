"""How a caller opens a layer, filters it, edits it and reads row ids on each transport."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from typing import Any

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.models import SourceDescriptor, SourceLocator

from .environment import ScenarioRun

GEOSERVICES = "geoservices-rest"
OGC = "ogc-features"
ODATA = "odata"
GRPC = "grpc"
REPLICA = "replica-sync"

EDIT_REQUEST_PATH = r"/(applyEdits|synchronizeReplica|geospatial\.v1\.FeatureService/ApplyEdits)$"


def open_client(run: ScenarioRun, base_url: str | None = None, **options: Any) -> HonuaClient:
    grpc_target = run.environment.grpc_target if run.transport == GRPC else None
    return HonuaClient(base_url or run.environment.values["proxyUrl"], grpc_target=grpc_target, **options)


def open_layer(client: HonuaClient | AsyncHonuaClient, run: ScenarioRun, layer_id: int | str) -> Any:
    """Open one layer of the seeded service the way the SDK documents it for the transport."""
    service = run.environment.service
    match run.transport:
        case "ogc-features":
            return client.collection(str(layer_id))
        case "odata":
            return client.source(
                SourceDescriptor(id=str(layer_id), protocol="odata", locator=SourceLocator(layer_id=layer_id))
            )
        case "grpc":
            return client.layer(service, layer_id, protocol="grpc", grpc_target=run.environment.grpc_target)
        case _:
            return client.layer(service, layer_id, protocol="geoservices-feature-service")


def id_field(transport: str) -> str:
    return "ObjectId" if transport == ODATA else "objectid"


def where(transport: str, condition: str) -> dict[str, str]:
    """The query option that carries a condition, in the filter language of the transport."""
    if transport == OGC:
        return {"cql_filter": condition}
    if transport == ODATA:
        return {"where": condition.replace(" = ", " eq ")}
    return {"where": condition}


def with_ids(transport: str, ids: Sequence[int], condition: str | None = None) -> dict[str, Any]:
    """Options that select rows by id, combined with an optional condition."""
    if transport != OGC:
        return {"ids": list(ids), **(where(transport, condition) if condition else {})}
    selected = ",".join(str(value) for value in ids)
    selection = f"{id_field(transport)} in ({selected})"
    return where(transport, f"({condition}) and {selection}" if condition else selection)


def inside_box(transport: str, box: Sequence[float], condition: str) -> dict[str, Any]:
    if transport != ODATA:
        return {"bbox": tuple(box), **where(transport, condition)}
    west, south, east, north = box
    ring = [[west, south], [east, south], [east, north], [west, north], [west, south]]
    return where(transport, f"{condition} and {intersects_text(transport, ring)}")


def intersects_text(transport: str, ring: Sequence[Sequence[float]]) -> str:
    polygon = "POLYGON((" + ",".join(f"{x} {y}" for x, y in ring) + "))"
    if transport == ODATA:
        return f"geo.intersects(Geometry,geography'SRID=4326;{polygon}')"
    return f"S_INTERSECTS(geometry, {polygon})"


def row_id(row: Any) -> int:
    return int(row.id)


def row_ids(rows: Iterable[Any]) -> list[int]:
    return [row_id(row) for row in rows]


def read_all(source: Any, **options: Any) -> tuple[Any, ...]:
    return tuple(source.query_all(**options))


def attributes_of(row: Any) -> Mapping[str, Any]:
    return row.properties


def delete_rows(client: HonuaClient, run: ScenarioRun, ids: Sequence[int]) -> int:
    """Delete editable rows with the call the transport offers and return how many deletes succeeded."""
    layer_id = run.environment.layer_id("editable")
    if run.transport in (OGC, ODATA):
        for object_id in ids:
            if run.transport == OGC:
                client.ogc_features().delete_item(str(layer_id), object_id)
            else:
                client.odata().delete_entity(layer_id, object_id)
        return len(ids)
    result = open_layer(client, run, layer_id).apply_edits(deletes=list(ids))
    return sum(outcome.success for outcome in result.delete_results)


def server_rows(run: ScenarioRun, layer: str, condition: str = "1=1") -> list[Mapping[str, Any]]:
    """Rows the server holds, read past the proxy so that armed faults and its log stay untouched."""
    with open_client(run, run.environment.values["serverUrl"]) as client:
        source = open_layer(client, replace(run, transport=GEOSERVICES), run.environment.layer_id(layer))
        return [attributes_of(row) for row in read_all(source, where=condition)]
