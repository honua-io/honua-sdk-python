"""``da`` shim -- 10 functions (3 cursor classes + 2 NumPy readers mapped, 5 stubbed).

The cursor classes and NumPy bridges operate on top of the
:class:`honua_sdk.source.Source` facade:

* ``SearchCursor`` -- read-only iteration over ``Source.iter_features``.
* ``UpdateCursor`` -- buffered updates flushed on ``__exit__`` or
  ``cursor.flush()``.
* ``InsertCursor`` -- buffered inserts flushed on ``__exit__`` or
  ``cursor.flush()``.
* ``FeatureClassToNumPyArray`` / ``TableToNumPyArray`` -- structured
  ``numpy.ndarray`` materialization over ``Source.iter_features`` (requires
  the optional ``numpy`` dependency).

The remaining 5 entries (Editor, Walk, the NumPy writers, ExtendTable) raise
:class:`~honua_gp._errors.HonuaGpUnsupportedError`. They are listed in the compatibility manifest so the matrix shows
them.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator, Mapping, Sequence
from contextlib import AbstractContextManager
from copy import deepcopy
from types import TracebackType
from typing import Any

from honua_gp._audit import _shape_of, record_call
from honua_gp._compat import anchor_for
from honua_gp._dispatch import raise_unsupported
from honua_gp._errors import (
    ExecuteError,
    HonuaGpConfigurationError,
    HonuaGpResolveError,
    HonuaGpUnsupportedError,
)
from honua_gp._geojson import geometry_centroid_xy
from honua_gp._layer_reads import DEFAULT_OID_FIELD, LayerReader, attrs_for_feature, oid_from_feature
from honua_gp._layer_reads import open_layer_source as _client_source
from honua_gp._output_artifact import OUTPUT_READ_ONLY_REASON, OutputArtifactSource
from honua_gp._session import get_session

from ._edits import _check_apply_edits_result, _EditResponse, _geometry_for_write


def _wrap_source_error(qualified: str, exc: BaseException) -> ExecuteError:
    """Wrap a ``Source`` backend failure in :class:`ExecuteError`.

    Mirrors the behaviour of ``dispatch_process`` / ``dispatch_admin`` /
    ``dispatch_source`` so cursor callers see the same ``ExecuteError``
    surface (with ``function``, ``error_kind``, ``compat_anchor``, and
    ``cause`` attached) as the rest of the shim. ``except
    ExecuteError:`` keeps catching every backend failure regardless of
    which entry point raised it.
    """

    return ExecuteError(
        f"{qualified} failed: {exc}",
        function=qualified,
        error_kind=exc.__class__.__name__,
        compat_anchor=anchor_for(qualified),
        cause=exc,
    )


_SQL_CLAUSE_TUPLE_LEN = 2
_LOGGER = logging.getLogger("honua_gp.da")
_SHAPE_TOKENS = frozenset({"SHAPE@", "SHAPE@JSON", "SHAPE@X", "SHAPE@Y", "SHAPE@XY"})


def _values_for_row(
    feature: Any, fields: Sequence[str], *, oid_field: str = DEFAULT_OID_FIELD
) -> tuple[Any, ...]:
    attrs = attrs_for_feature(feature)

    geometry = getattr(feature, "geometry", None)
    if geometry is None and isinstance(feature, Mapping):
        geometry = feature.get("geometry")

    out: list[Any] = []
    for field in fields:
        upper = field.upper()
        if upper in _SHAPE_TOKENS:
            out.append(_shape_value(geometry, upper))
        elif upper == "OID@":
            out.append(oid_from_feature(feature, attrs, oid_field=oid_field))
        else:
            out.append(attrs.get(field))
    return tuple(out)


def _shape_value(geometry: Any, shape_field: str) -> Any:
    if geometry is None:
        return None
    if shape_field == "SHAPE@JSON":
        try:
            return json.dumps(geometry)
        except (TypeError, ValueError):
            return None
    if shape_field == "SHAPE@":
        return geometry
    xy = geometry_centroid_xy(geometry)
    if xy is None:
        return None
    return xy[0] if shape_field == "SHAPE@X" else (xy[1] if shape_field == "SHAPE@Y" else xy)


def _payload_for_row(
    row: Sequence[Any], fields: Sequence[str], *, oid_field: str = DEFAULT_OID_FIELD
) -> dict[str, Any]:
    # Explicit length check so a short / long row surfaces as
    # HonuaGpConfigurationError (which subclasses ExecuteError) instead of
    # the bare ValueError that ``zip(..., strict=True)`` would otherwise raise
    # past the documented ``except ExecuteError:`` catch surface.
    if len(row) != len(fields):
        raise HonuaGpConfigurationError(
            f"cursor edit row has {len(row)} value(s) but field_names declares "
            f"{len(fields)}; the row must match the cursor's field list."
        )
    attributes: dict[str, Any] = {}
    tokens: dict[str, Any] = {}
    for value, field in zip(row, fields, strict=True):
        upper = field.upper()
        if upper.startswith("SHAPE@"):
            if upper in tokens:
                raise HonuaGpConfigurationError(f"Duplicate geometry token {field}.")
            tokens[upper] = value
        elif upper == "OID@":
            attributes[oid_field] = value
        else:
            attributes[field] = value
    geometry = _geometry_for_write(tokens)
    payload: dict[str, Any] = {"attributes": attributes}
    if geometry is not None:
        payload["geometry"] = geometry
    return deepcopy(payload)


def _out_fields_for_cursor(
    fields: Sequence[str], *, oid_field: str = DEFAULT_OID_FIELD
) -> tuple[str, ...] | None:
    if any(field == "*" for field in fields):
        return None
    out_fields: list[str] = []
    for field in fields:
        upper = field.upper()
        if upper == "OID@":
            out_fields.append(oid_field)
        elif upper in _SHAPE_TOKENS:
            continue
        else:
            out_fields.append(field)
    if not out_fields:
        return None
    return tuple(dict.fromkeys(out_fields))


def _return_geometry_for_cursor(fields: Sequence[str]) -> bool:
    return any(field.upper() in _SHAPE_TOKENS for field in fields)


def _unsupported_search_cursor_option(option: str, detail: str) -> None:
    raise HonuaGpUnsupportedError(
        "da.SearchCursor",
        compat_anchor=anchor_for("da.SearchCursor"),
        replacement_hint=f"{option} is not supported by honua-gp SearchCursor. {detail}",
    )


def _order_by_from_sql_clause(sql_clause: Any) -> str | None:
    if sql_clause is None:
        return None
    if not isinstance(sql_clause, (tuple, list)) or len(sql_clause) != _SQL_CLAUSE_TUPLE_LEN:
        _unsupported_search_cursor_option(
            "sql_clause",
            "Pass a two-item (prefix, postfix) tuple; only ORDER BY postfix clauses are translated.",
        )

    prefix, postfix = sql_clause
    if prefix not in (None, "") and str(prefix).strip():
        _unsupported_search_cursor_option(
            "sql_clause prefix",
            "DISTINCT, TOP, and other SQL prefixes are not exposed by the Source query facade.",
        )
    if postfix in (None, "") or not str(postfix).strip():
        return None

    text = str(postfix).strip()
    marker = "ORDER BY "
    if text.upper().startswith(marker):
        order_by = text[len(marker) :].strip()
        if order_by:
            return order_by
    _unsupported_search_cursor_option(
        "sql_clause postfix",
        "Only ORDER BY postfix clauses are translated to the Source query order_by option.",
    )
    return None


class _BaseCursor:
    """Common scaffolding for cursor classes."""

    qualified_name: str = ""

    def __init__(
        self,
        in_table: str,
        field_names: str | Sequence[str],
        where_clause: str | None = None,
        **extra: Any,
    ) -> None:
        if isinstance(field_names, str):
            self.fields: tuple[str, ...] = (field_names,)
        else:
            self.fields = tuple(field_names)
        self.in_table = str(in_table)
        self.where_clause = where_clause
        self.extra = extra
        self._record_cm: AbstractContextManager[dict[str, Any]] | None = None
        self._record: dict[str, Any] | None = None
        self._entered = False
        self._closed = False

    def __enter__(self) -> "_BaseCursor":
        if self._entered:
            raise HonuaGpConfigurationError(f"{self.qualified_name} is already open.")
        self._record_cm = record_call(
            self.qualified_name,
            args=(self.in_table, list(self.fields), self.where_clause),
            kwargs=self.extra,
            writer=get_session().audit_writer(),
        )
        self._record = self._record_cm.__enter__()
        self._entered = True
        self._closed = False
        try:
            self._open()
        except BaseException as exc:
            # _open() failed before the caller's `with` block started, so
            # __exit__ will not be called. Close the audit record with the
            # real exception so the error_kind reflects the actual failure
            # (e.g. HonuaGpConfigurationError) instead of a stray
            # GeneratorExit when the record context is garbage-collected.
            cm = self._record_cm
            self._record_cm = None
            self._entered = False
            self._closed = True
            if cm is not None:
                try:
                    cm.__exit__(type(exc), exc, exc.__traceback__)
                except Exception:
                    _LOGGER.debug("Ignoring audit context exit failure during cursor open", exc_info=True)
            raise
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if not self._entered:
            return
        close_failure: BaseException | None = None
        try:
            self._close(exc_type, exc, tb)
        except BaseException as close_exc:
            close_failure = close_exc

        # When the user block exited cleanly but _close raised (typically a
        # flush failure), the audit record must reflect the close-time
        # exception. Without this, record_call sees exc_type=None and writes
        # status="ok" even though the caller saw an exception.
        if exc_type is None and close_failure is not None:
            audit_type: type[BaseException] | None = type(close_failure)
            audit_exc: BaseException | None = close_failure
            audit_tb = close_failure.__traceback__
        else:
            audit_type, audit_exc, audit_tb = exc_type, exc, tb

        try:
            if self._record_cm is not None:
                self._record_cm.__exit__(audit_type, audit_exc, audit_tb)
        finally:
            self._record_cm = None
            self._closed = True
            self._entered = False

        if close_failure is not None:
            raise close_failure

    def __iter__(self) -> Iterator[Any]:
        self._ensure_open()
        return self

    def __next__(self) -> Any:  # pragma: no cover - overridden
        raise NotImplementedError

    def reset(self) -> None:
        """Re-iterate from the start; mirrors the scripting API cursor semantics."""

        self._ensure_open()
        self._reset()

    def close(self) -> None:
        if not self._closed and self._entered:
            self.__exit__(None, None, None)

    # subclasses implement these
    def _open(self) -> None: ...
    def _close(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...
    def _reset(self) -> None: ...

    def _ensure_open(self) -> None:
        if not self._entered:
            cursor_name = self.qualified_name.split(".")[-1]
            raise HonuaGpConfigurationError(
                f"{self.qualified_name} must be used as a context manager: with da.{cursor_name}(...) as cursor:"
            )


class SearchCursor(_BaseCursor):
    """Read-only iteration over the configured Honua source."""

    qualified_name = "da.SearchCursor"

    def __init__(
        self,
        in_table: str,
        field_names: str | Sequence[str],
        where_clause: str | None = None,
        spatial_reference: Any = None,
        explode_to_points: bool | None = None,
        sql_clause: Any = None,
    ) -> None:
        super().__init__(
            in_table,
            field_names,
            where_clause,
            spatial_reference=spatial_reference,
            explode_to_points=explode_to_points,
            sql_clause=sql_clause,
        )
        self._iterator: Iterator[Any] | None = None
        self._count = 0
        self._oid_field: str = DEFAULT_OID_FIELD

    def _open(self) -> None:
        self._reset()
        self._layer = LayerReader(*_client_source(self.in_table))
        self._oid_field = self._layer.oid_field

    def _query_kwargs(self) -> dict[str, Any]:
        kwargs: dict[str, Any] = {}
        out_fields = _out_fields_for_cursor(self.fields, oid_field=self._oid_field)
        if out_fields is not None:
            kwargs["fields"] = out_fields
        kwargs["include_geometry"] = _return_geometry_for_cursor(self.fields)
        if self.extra.get("spatial_reference") is not None:
            kwargs["crs"] = self.extra["spatial_reference"]
        if self.extra.get("explode_to_points"):
            _unsupported_search_cursor_option(
                "explode_to_points",
                "The Source facade does not expose point-explosion semantics.",
            )
        order_by = _order_by_from_sql_clause(self.extra.get("sql_clause"))
        if order_by:
            kwargs["order_by"] = order_by
        return kwargs

    def _reset(self) -> None:
        self._iterator = None
        self._count = 0

    def __next__(self) -> tuple[Any, ...]:
        # _ensure_open() guards direct ``next(cursor)`` calls (before
        # ``__enter__`` ran or after ``__exit__`` closed the cursor). Without
        # it, a cursor object whose context exited can still yield rows from
        # the cached iterator, and a cursor used outside ``with`` raises a
        # bare ``AttributeError`` for the missing ``_layer`` that
        # ``_wrap_source_error`` then mislabels as a backend failure.
        self._ensure_open()
        if self._iterator is None:
            try:
                self._iterator = self._layer.features(self.where_clause, **self._query_kwargs())
            except (ExecuteError, HonuaGpConfigurationError, HonuaGpResolveError):
                raise
            except Exception as exc:
                raise _wrap_source_error(self.qualified_name, exc) from exc
        try:
            feature = next(self._iterator)
        except StopIteration:
            if self._record is not None:
                self._record["result_shape"] = _shape_of({"rows": self._count})
            raise
        except (ExecuteError, HonuaGpConfigurationError, HonuaGpResolveError):
            raise
        except Exception as exc:
            raise _wrap_source_error(self.qualified_name, exc) from exc
        self._count += 1
        return _values_for_row(feature, self.fields, oid_field=self._oid_field)

    def _close(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._record is not None and self._record.get("result_shape") is None:
            self._record["result_shape"] = _shape_of({"rows": self._count})
        self._reset()


class UpdateCursor(_BaseCursor):
    """Buffered updates flushed on context-exit or explicit ``cursor.flush()``."""

    qualified_name = "da.UpdateCursor"

    def __init__(
        self,
        in_table: str,
        field_names: str | Sequence[str],
        where_clause: str | None = None,
    ) -> None:
        super().__init__(in_table, field_names, where_clause)
        self._iterator: Iterator[Any] | None = None
        self._current_feature: Any | None = None
        self._updates: list[dict[str, Any]] = []
        self._deletes: list[Any] = []
        self._count = 0
        self._updated = 0
        self._deleted = 0
        self._oid_field: str = DEFAULT_OID_FIELD

    def _open(self) -> None:
        self._layer = LayerReader(*_client_source(self.in_table))
        self._source = self._layer.source
        if isinstance(self._source, OutputArtifactSource):
            raise self._source.refusal(self.qualified_name, OUTPUT_READ_ONLY_REASON)
        self._oid_field = self._layer.oid_field
        self._reset()
        self._updated = 0
        self._deleted = 0

    def _reset(self) -> None:
        self._iterator = None
        self._current_feature = None
        self._count = 0

    def _selection(self) -> Iterator[Any]:
        kwargs: dict[str, Any] = {"include_geometry": _return_geometry_for_cursor(self.fields)}
        fields = _out_fields_for_cursor(self.fields, oid_field=self._oid_field)
        if fields is not None:
            kwargs["fields"] = fields if self._oid_field in fields else (*fields, self._oid_field)
        return self._layer.editable_features(self.where_clause, **kwargs)

    def __next__(self) -> list[Any]:
        self._ensure_open()
        if self._iterator is None:
            try:
                self._iterator = self._selection()
            except (ExecuteError, HonuaGpConfigurationError, HonuaGpResolveError):
                raise
            except Exception as exc:
                raise _wrap_source_error(self.qualified_name, exc) from exc
        try:
            feature = next(self._iterator)
        except StopIteration:
            if self._record is not None:
                self._record["result_shape"] = _shape_of({
                    "rows": self._count,
                    "updates": self._updated,
                    "deletes": self._deleted,
                })
            raise
        except (ExecuteError, HonuaGpConfigurationError, HonuaGpResolveError):
            raise
        except Exception as exc:
            raise _wrap_source_error(self.qualified_name, exc) from exc
        self._current_feature = feature
        self._count += 1
        return list(_values_for_row(feature, self.fields, oid_field=self._oid_field))

    def updateRow(self, row: Sequence[Any]) -> None:
        self._ensure_open()
        if self._current_feature is None:
            raise HonuaGpConfigurationError("updateRow called before the cursor produced a row.")
        payload = _payload_for_row(row, self.fields, oid_field=self._oid_field)
        oid = self._extract_oid(self._current_feature)
        if oid is None:
            raise HonuaGpConfigurationError("updateRow requires an OID-bearing row; include OID@ in field_names.")
        payload.setdefault("attributes", {})[self._oid_field] = oid
        self._updates.append(payload)
        self._updated += 1

    def deleteRow(self) -> None:
        self._ensure_open()
        if self._current_feature is None:
            raise HonuaGpConfigurationError("deleteRow called before the cursor produced a row.")
        oid = self._extract_oid(self._current_feature)
        if oid is None:
            raise HonuaGpConfigurationError("deleteRow requires an OID-bearing row; include OID@ in field_names.")
        self._deletes.append(oid)
        self._deleted += 1

    def flush(self) -> _EditResponse | None:
        """Send buffered updates / deletes to the server. Safe to call repeatedly."""

        self._ensure_open()
        if not self._updates and not self._deletes:
            return None
        if not hasattr(self._source, "apply_edits"):
            raise HonuaGpConfigurationError("Configured source does not expose apply_edits.")
        expected = {
            "updateResults": [item["attributes"][self._oid_field] for item in self._updates],
            "deleteResults": tuple(self._deletes),
        }
        kwargs: dict[str, Any] = {}
        if self._updates:
            kwargs["updates"], self._updates = self._updates, []
        if self._deletes:
            kwargs["deletes"], self._deletes = self._deletes, []
        try:
            result = self._source.apply_edits(**kwargs)
        except (ExecuteError, HonuaGpConfigurationError, HonuaGpResolveError):
            raise
        except Exception as exc:
            raise _wrap_source_error(self.qualified_name, exc) from exc
        return _check_apply_edits_result(result, expected, qualified_name=self.qualified_name)

    def _close(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        try:
            if exc_type is not None:
                return
            self.flush()
        finally:
            self._updates.clear()
            self._deletes.clear()
        if self._record is not None and self._record.get("result_shape") is None:
            self._record["result_shape"] = _shape_of({
                "rows": self._count,
                "updates": self._updated,
                "deletes": self._deleted,
            })

    def _extract_oid(self, feature: Any) -> Any:
        return oid_from_feature(feature, attrs_for_feature(feature), oid_field=self._oid_field)


class InsertCursor(_BaseCursor):
    """Buffered inserts flushed on context-exit or explicit ``cursor.flush()``."""

    qualified_name = "da.InsertCursor"

    def __init__(self, in_table: str, field_names: str | Sequence[str]) -> None:
        super().__init__(in_table, field_names, None)
        self._inserts: list[dict[str, Any]] = []
        self._inserted = 0
        self._oid_field: str = DEFAULT_OID_FIELD

    def _open(self) -> None:
        self._layer = LayerReader(*_client_source(self.in_table))
        self._source = self._layer.source
        if isinstance(self._source, OutputArtifactSource):
            raise self._source.refusal(self.qualified_name, OUTPUT_READ_ONLY_REASON)
        self._oid_field = self._layer.oid_field
        self._inserted = 0

    def reset(self) -> None:
        # Real ``da.InsertCursor`` does not expose ``reset()``: there is
        # nothing to iterate, and the inherited ``BaseCursor.reset`` would
        # discard the buffered inserts via ``_reset`` without ever calling
        # ``apply_edits`` -- a silent data loss. Refuse the call explicitly so
        # the caller decides whether to ``flush()`` or abandon the buffer.
        self._ensure_open()
        raise HonuaGpConfigurationError(
            "InsertCursor does not support reset(); call flush() to send "
            "buffered inserts or exit the context to flush on __exit__."
        )

    def insertRow(self, row: Sequence[Any]) -> int:
        self._ensure_open()
        payload = _payload_for_row(row, self.fields, oid_field=self._oid_field)
        self._inserts.append(payload)
        self._inserted += 1
        return self._inserted  # The scripting API returns the new OID; this is a 1-based index before flush.

    def flush(self) -> _EditResponse | None:
        self._ensure_open()
        if not self._inserts:
            return None
        if not hasattr(self._source, "apply_edits"):
            raise HonuaGpConfigurationError("Configured source does not expose apply_edits.")
        inserts, self._inserts = self._inserts, []
        expected = {"addResults": [None] * len(inserts)}
        try:
            result = self._source.apply_edits(adds=inserts)
        except (ExecuteError, HonuaGpConfigurationError, HonuaGpResolveError):
            raise
        except Exception as exc:
            raise _wrap_source_error(self.qualified_name, exc) from exc
        return _check_apply_edits_result(result, expected, qualified_name=self.qualified_name)

    def _close(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        try:
            if exc_type is not None:
                return
            self.flush()
        finally:
            self._inserts.clear()
        if self._record is not None and self._record.get("result_shape") is None:
            self._record["result_shape"] = _shape_of({"inserts": self._inserted})


# Stubs


def Editor(*args: Any, **kwargs: Any) -> Any:
    raise_unsupported("da.Editor", args=args, kwargs=kwargs)


def Walk(*args: Any, **kwargs: Any) -> Any:
    raise_unsupported("da.Walk", args=args, kwargs=kwargs)


def TableToNumPyArray(*args: Any, **kwargs: Any) -> Any:
    from honua_gp._numpy_bridge import table_to_numpy_array

    return table_to_numpy_array(*args, **kwargs)


def FeatureClassToNumPyArray(*args: Any, **kwargs: Any) -> Any:
    from honua_gp._numpy_bridge import feature_class_to_numpy_array

    return feature_class_to_numpy_array(*args, **kwargs)


def NumPyArrayToTable(*args: Any, **kwargs: Any) -> Any:
    raise_unsupported("da.NumPyArrayToTable", args=args, kwargs=kwargs)


def NumPyArrayToFeatureClass(*args: Any, **kwargs: Any) -> Any:
    raise_unsupported("da.NumPyArrayToFeatureClass", args=args, kwargs=kwargs)


def ExtendTable(*args: Any, **kwargs: Any) -> Any:
    raise_unsupported("da.ExtendTable", args=args, kwargs=kwargs)


__all__ = [
    "Editor",
    "ExtendTable",
    "FeatureClassToNumPyArray",
    "InsertCursor",
    "NumPyArrayToFeatureClass",
    "NumPyArrayToTable",
    "SearchCursor",
    "TableToNumPyArray",
    "UpdateCursor",
    "Walk",
]
