"""Read the server layer or job result a script names, inside its filter and selection."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
from functools import cached_property
from typing import Any

from honua_sdk import Query, Source
from honua_sdk.errors import HonuaCapabilityNotSupportedError, HonuaError, HonuaResponseError

from ._errors import ExecuteError, HonuaGpConfigurationError, HonuaGpUnsupportedError
from ._layer_fields import LayerField, fields_of_schema
from ._output_artifact import output_source_for
from ._projector_helpers import combine_where, layer_srid
from ._resolve import confirm_layer, descriptor_mapping, is_layer_id, resolve
from ._session import HonuaSession, LayerAlias, get_session

DEFAULT_OID_FIELD = "OBJECTID"
ID_BATCH_SIZE = 200
_OID_KEYS: tuple[str, ...] = ("OBJECTID", "objectid", "objectId", "oid", "FID")


def layer_alias(name: Any, *, session: HonuaSession) -> LayerAlias | None:
    return session.get_layer(name) if isinstance(name, str) else None


def open_layer_source(name: Any, *, session: HonuaSession | None = None) -> tuple[Any, LayerAlias | None]:
    """Return the source behind ``name`` and its alias, once the server confirms the layer."""

    session = session or get_session()
    alias = layer_alias(name, session=session)
    output_source = output_source_for(alias)
    if output_source is not None:
        return output_source, alias
    resolved = resolve(name, session=session)
    client = session.client()
    if not hasattr(client, "source"):
        raise HonuaGpConfigurationError("Configured Honua client does not expose Source facade.")
    confirm_layer(resolved, session=session)
    return client.source(descriptor_mapping(resolved, session=session)), alias


def open_layer(name: Any, *, session: HonuaSession | None = None) -> LayerReader:
    return LayerReader(*open_layer_source(name, session=session))


def dataset_srid(name: Any, *, session: HonuaSession) -> int | None:
    """The spatial reference of the layer or job result a script names, when it is known."""

    alias = layer_alias(name, session=session)
    if alias is not None and alias.output is not None:
        return alias.output.srid or layer_srid(alias.output.origin, session=session)
    if alias is None and is_layer_id(name):
        # Its service, and so its spatial reference, is not known.
        return None
    return layer_srid(confirm_layer(resolve(name, session=session), session=session).uri, session=session)


# Object ids


def _extract_oid_from_mapping(mapping: Mapping[str, Any]) -> str | None:
    for key in ("objectIdFieldName", "objectIdField"):
        candidate = mapping.get(key)
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return None


def read_schema(source: Any) -> Any:
    """The source's schema, or ``None`` when it does not give one."""

    return _schema_and_error(source)[0]


def _schema_and_error(source: Any) -> tuple[Any, Exception | None]:
    schema_fn = getattr(source, "schema", None)
    if not callable(schema_fn):
        return None, None
    try:
        return schema_fn(), None
    except (HonuaError, HonuaGpUnsupportedError, NotImplementedError) as error:
        return None, error


def resolve_oid_field(source: Any) -> str:
    return object_id_field(read_schema(source))


def object_id_field(schema: Any) -> str:
    """Resolve the layer's actual ``objectIdFieldName`` from layer metadata.

    Falls back to ``"OBJECTID"`` only when there is no schema or the schema
    does not advertise an OID field name.
    """

    if schema is None:
        return DEFAULT_OID_FIELD

    direct = getattr(schema, "object_id_field", None)
    if isinstance(direct, str) and direct.strip():
        return direct.strip()

    for mapping in (getattr(schema, "raw", None), schema):
        if isinstance(mapping, Mapping):
            found = _extract_oid_from_mapping(mapping)
            if found is not None:
                return found

    return next((field.name for field in fields_of_schema(schema) if field.is_object_id), DEFAULT_OID_FIELD)


def _oid_from_attrs(attrs: Mapping[str, Any], *, oid_field: str = DEFAULT_OID_FIELD) -> Any:
    """Return the first present OID-shaped value in ``attrs``.

    Uses explicit key-presence checks so a valid zero-valued OID
    (``OBJECTID = 0`` / ``FID = 0``) is preserved rather than collapsed to
    ``None`` by a ``get(...) or ...`` falsy chain.
    """

    if oid_field in attrs:
        return attrs[oid_field]
    for key in _OID_KEYS:
        if key in attrs:
            return attrs[key]
    return None


def attrs_for_feature(feature: Any) -> dict[str, Any]:
    """Extract the attribute/property mapping from any feature shape a Source yields.

    ``honua_sdk.models.QueryFeature`` exposes GeoJSON-shaped ``.properties``;
    custom sources may yield objects with ``.attributes`` or plain mappings.
    """

    if hasattr(feature, "attributes"):
        return dict(feature.attributes or {})
    if hasattr(feature, "properties"):
        return dict(feature.properties or {})
    if isinstance(feature, dict):
        return dict(feature.get("attributes") or feature.get("properties") or {})
    return {}


def oid_from_feature(feature: Any, attrs: Mapping[str, Any], *, oid_field: str = DEFAULT_OID_FIELD) -> Any:
    """Resolve a feature's OID, preferring the SDK's protocol-neutral ``.id``.

    ``QueryFeature.id`` is the SDK's already-resolved stable identifier and
    does not depend on how the server names its object-id field.
    """

    feature_id = getattr(feature, "id", None)
    if feature_id is not None:
        return feature_id
    return _oid_from_attrs(attrs, oid_field=oid_field)


@dataclass(frozen=True)
class LayerReader:
    """Reads that stay inside a layer's filter and its selected features."""

    source: Any
    alias: LayerAlias | None = None

    @cached_property
    def _schema_read(self) -> tuple[Any, Exception | None]:
        return _schema_and_error(self.source)

    @property
    def _schema(self) -> Any:
        return self._schema_read[0]

    @property
    def schema_error(self) -> Exception | None:
        """Why the source gives no schema, when reading it failed."""

        return self._schema_read[1]

    @cached_property
    def oid_field(self) -> str:
        return object_id_field(self._schema)

    @cached_property
    def fields(self) -> tuple[LayerField, ...]:
        """The fields of the layer, in its order; empty when the source does not list them."""

        return fields_of_schema(self._schema)

    @cached_property
    def geometry_type(self) -> str | None:
        """Geometry type reported by the layer schema, if known."""

        direct = getattr(self._schema, "geometry_type", None)
        if isinstance(direct, str) and direct.strip():
            return direct.strip()
        raw = getattr(self._schema, "raw", None)
        if isinstance(raw, Mapping):
            candidate = raw.get("geometryType") or raw.get("geometry_type")
            if isinstance(candidate, str) and candidate.strip():
                return candidate.strip()
        return None

    @property
    def filter(self) -> str | None:
        return self.alias.where if self.alias is not None else None

    @property
    def object_ids(self) -> frozenset[int] | None:
        """The features the layer is limited to; ``None`` when only its filter applies."""

        return self.alias.visible_ids if self.alias is not None else None

    def whole_layer(self) -> LayerReader:
        """The same layer without its selection."""

        if self.alias is None:
            return self
        return LayerReader(self.source, replace(self.alias, selection=None))

    def features(self, where: str | None = None, **options: Any) -> Iterator[Any]:
        options = self._query_options(where, options)
        if self.object_ids is None:
            features: Iterator[Any] = iter(self.source.iter_features(**options))
            return features
        return self._selected(self.source.iter_features, options)

    def editable_features(self, where: str | None = None, **options: Any) -> Iterator[Any]:
        """Features that an edit made while iterating cannot remove from the iteration."""

        if not isinstance(self.source, Source):
            # Custom sources may expose only iter_features, without ID filtering.
            return iter(tuple(self.features(where, **options)))
        options = self._query_options(where, options)
        if self.object_ids is None:
            return self._snapshot_features(**options)
        return self._selected(self._snapshot_features, options)

    def count(self) -> int:
        if self.object_ids is not None:
            return sum(1 for _ in self.features(fields=(self.oid_field,), include_geometry=False))
        if isinstance(self.source, Source):
            count_query = Query(where=self.filter, aggregation={"return_count_only": True})
            result = self.source.query(count_query)
            total = getattr(result, "total_count", None)
            if isinstance(total, int) and not isinstance(total, bool):
                return total
            features = getattr(result, "features", None)
            return len(features) if features is not None else 0
        count_fn = getattr(self.source, "count", None)
        if callable(count_fn):
            try:
                counted = count_fn(where=self.filter) if self.filter else count_fn()
            except (HonuaCapabilityNotSupportedError, HonuaResponseError):
                pass
            else:
                if isinstance(counted, int) and not isinstance(counted, bool):
                    return counted
        result = self.source.query(where=self.filter) if self.filter else self.source.query()
        total = getattr(result, "total_count", None)
        if isinstance(total, int):
            return total
        features = getattr(result, "features", None)
        return len(features) if features is not None else 0

    def matching_ids(self, where: str | None = None, **options: Any) -> frozenset[int]:
        rows = self.features(where, fields=(self.oid_field,), include_geometry=False, **options)
        return frozenset(self._object_id(row) for row in rows)

    def _query_options(self, where: str | None, options: dict[str, Any]) -> dict[str, Any]:
        combined = combine_where(self.filter, where)
        return {"where": combined, **options} if combined else options

    def _snapshot_features(self, **options: Any) -> Iterator[Any]:
        # The SDK snapshots ids and finishes paging each batch before yielding
        # its rows, so a flush can safely change the filtered field mid-loop.
        return (row.feature for row in self.source.update_cursor(**options))

    def _selected(self, read: Any, options: dict[str, Any]) -> Iterator[Any]:
        fields = options.get("fields")
        if fields is not None and self.oid_field not in fields:
            options = {**options, "fields": (*fields, self.oid_field)}
        object_ids = sorted(self.object_ids or ())
        if options.get("order_by") and len(object_ids) > ID_BATCH_SIZE:
            # Batches would each be sorted on their own, so read in order and drop the rest.
            yield from self._limited_to(frozenset(object_ids), read(**options))
            return
        for start in range(0, len(object_ids), ID_BATCH_SIZE):
            batch = object_ids[start : start + ID_BATCH_SIZE]
            yield from self._limited_to(frozenset(batch), read(ids=batch, **options))

    def _limited_to(self, object_ids: frozenset[int], rows: Iterable[Any]) -> Iterator[Any]:
        return (row for row in rows if self._object_id(row) in object_ids)

    def _object_id(self, feature: Any) -> int:
        attrs = attrs_for_feature(feature)
        for value in (oid_from_feature(feature, attrs, oid_field=self.oid_field), attrs.get(self.oid_field)):
            if isinstance(value, int) and not isinstance(value, bool):
                return value
            if isinstance(value, str) and value.strip().removeprefix("-").isdecimal():
                return int(value)
        raise ExecuteError(
            "The server returned a feature without an integer object id, so honua_gp cannot tell "
            "whether it is selected.",
            error_kind="missing_object_id",
        )


__all__ = [
    "DEFAULT_OID_FIELD",
    "LayerReader",
    "attrs_for_feature",
    "dataset_srid",
    "layer_alias",
    "oid_from_feature",
    "open_layer",
    "open_layer_source",
    "resolve_oid_field",
]
