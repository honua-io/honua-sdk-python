"""A spatial join puts the join layer's fields on the target features."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from types import SimpleNamespace
from typing import Any

import pytest
from _promoted_fakes import NumberedLayersClient, ScriptedProcesses, fc_result

import honua_gp
from honua_gp._session import LayerAlias
from honua_sdk import Feature

ADDRESSES = "honua://services/city/0"
PARCELS = "honua://services/city/1"


def _fields(*names: str) -> tuple[dict[str, str], ...]:
    attributes = tuple({"name": name, "type": "esriFieldTypeString"} for name in names)
    return ({"name": "objectid", "type": "esriFieldTypeOID"}, *attributes, {"name": "shape", "type": "geometry"})


class CityClient(NumberedLayersClient):
    """A service with an address layer (0) and a parcel layer (1)."""

    def __init__(self, parcel_fields: Sequence[Mapping[str, str]], addresses: Sequence[Mapping[str, Any]]) -> None:
        self._fields = {0: _fields("name", "status"), 1: tuple(parcel_fields)}
        self._addresses = addresses
        self.queries: list[dict[str, Any]] = []

    def schema(self, layer_id: int) -> Any:
        return SimpleNamespace(srid=4326, fields=self._fields[layer_id])

    def query_items(self, layer_id: int, **query: Any) -> Iterator[Feature]:
        self.queries.append({"layer": layer_id, **query})
        return iter([Feature(attributes={}, raw={"type": "Feature", "properties": dict(address)}) for address in self._addresses])


def _joined_row(**properties: Any) -> dict[str, Any]:
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [0, 0]}, "properties": properties}


def _join(
    client: CityClient, *rows: dict[str, Any], target: str = ADDRESSES, **options: Any
) -> tuple[Mapping[str, Any], list[dict[str, Any]]]:
    processes = ScriptedProcesses(fc_result(list(rows)))
    honua_gp.configure(client=client, processes_client=processes)
    honua_gp.analysis.SpatialJoin(target, PARCELS, "joined", **options)
    alias = honua_gp._session.get_session().get_layer("joined")
    return processes.calls[0][1]["inputs"], [dict(row["properties"]) for row in alias.output.features]


def test_each_target_gets_the_first_match_of_every_join_field() -> None:
    client = CityClient(_fields("owner", "zone"), addresses=[])
    inputs, rows = _join(
        client,
        _joined_row(objectid=1, name="a", owner=["Ada", "Ben"], zone=[None, "R1"], JOIN_COUNT=2),
        _joined_row(objectid=2, name="b", owner=[], zone=[], JOIN_COUNT=0),
    )
    assert inputs["carryFields"] == "owner,zone"
    assert rows == [
        {"objectid": 1, "name": "a", "owner": "Ada", "zone": None, "JOIN_COUNT": 2},
        {"objectid": 2, "name": "b", "owner": None, "zone": None, "JOIN_COUNT": 0},
    ]
    assert client.queries == []


def test_a_cursor_reads_the_joined_fields() -> None:
    _join(CityClient(_fields("owner"), addresses=[]), _joined_row(objectid=1, name="a", owner=["Ada"], JOIN_COUNT=1))
    with honua_gp.da.SearchCursor("joined", ["name", "owner"]) as cursor:
        assert list(cursor) == [("a", "Ada")]


def test_a_join_field_with_a_target_field_name_stands_beside_it() -> None:
    client = CityClient(_fields("name", "name_1"), addresses=[{"objectid": 1, "name": "Elm Street 4"}])
    inputs, rows = _join(
        client,
        _joined_row(objectid=1, status="open", name=["Parcel 9"], name_1=["old"], JOIN_COUNT=1),
        where_clause="status = 'open'",
    )
    assert inputs["carryFields"] == "name,name_1"
    assert rows == [
        {
            "objectid": 1, "status": "open", "name": "Elm Street 4", "name_1": "old", "name_2": "Parcel 9",
            "JOIN_COUNT": 1,
        }
    ]
    assert client.queries == [
        {
            "layer": 0, "where": "status = 'open'", "out_fields": ("objectid", "name"), "return_geometry": False,
            "extra_params": {"f": "geojson"},
        }
    ]


def test_the_values_of_a_selected_target_are_read_by_object_id() -> None:
    client = CityClient(_fields("name"), addresses=[{"objectid": 1, "name": "Elm Street 4"}])
    honua_gp.configure(client=client)
    selected = frozenset(range(1, 251))
    honua_gp._session.get_session().register_layer(LayerAlias("picked", ADDRESSES, "name <> 'x'", selection=selected))
    inputs, _ = _join(client, _joined_row(objectid=1, name=["Parcel 9"], JOIN_COUNT=1), target="picked")
    assert (inputs["where"], inputs["objectIds"]) == ("name <> 'x'", ",".join(map(str, range(1, 251))))
    assert [(query["where"], query["extra_params"]["objectIds"]) for query in client.queries] == [
        ("name <> 'x'", ",".join(map(str, range(1, 201)))), ("name <> 'x'", ",".join(map(str, range(201, 251)))),
    ]


def test_a_target_without_an_object_id_field_does_not_mix_up_its_rows() -> None:
    client = CityClient(_fields("name"), addresses=[{"name": "A"}, {"name": "B"}])
    client._fields[0] = ({"name": "name", "type": "esriFieldTypeString"},)
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="no object id field"):
        _join(client, _joined_row(name=["Parcel 9"], JOIN_COUNT=1))


def test_a_target_added_during_the_join_is_not_given_a_wrong_name() -> None:
    client = CityClient(_fields("name"), addresses=[{"objectid": 1, "name": "Elm Street 4"}])
    with pytest.raises(honua_gp.ExecuteError, match="target feature 2"):
        _join(client, _joined_row(objectid=2, name=["Parcel 9"], JOIN_COUNT=1))
    with pytest.raises(honua_gp.HonuaGpResolveError):
        honua_gp.management.GetCount("joined")


@pytest.mark.parametrize("name", ["JOIN_COUNT", "objectid"])
def test_a_join_field_that_the_output_needs_is_refused(name: str) -> None:
    parcels = ({"name": "fid", "type": "esriFieldTypeOID"}, {"name": name, "type": "esriFieldTypeInteger"})
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match=name):
        _join(CityClient(parcels, addresses=[]))


def test_a_join_layer_without_attributes_asks_for_none() -> None:
    inputs, rows = _join(CityClient(_fields(), addresses=[]), _joined_row(objectid=1, name="a", JOIN_COUNT=1))
    assert "carryFields" not in inputs
    assert rows == [{"objectid": 1, "name": "a", "JOIN_COUNT": 1}]


def test_a_join_layer_whose_fields_are_unknown_is_refused() -> None:
    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="does not list the fields"):
        _join(CityClient((), addresses=[]))
