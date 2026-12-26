"""Tests for Arrow verification schema metadata and Source.query protocol error text."""

from __future__ import annotations

import json

import pytest
from honua_sdk import HonuaCapabilityNotSupportedError, Query, QueryFeature, Result, SourceDescriptor
from honua_sdk._source_query import _feature_query_for_source
from honua_sdk.arrow import _VERIFICATION_METADATA_KEY, result_to_arrow
from honua_sdk.models import ReadVerification, SourceLocator


def test_unsupported_source_query_reason_lists_grpc() -> None:
    descriptor = SourceDescriptor(id="svc", protocol="wfs", locator=SourceLocator(url="https://example.test/wfs"))
    with pytest.raises(HonuaCapabilityNotSupportedError, match="FeatureServer, OGC Features, STAC, OData, and gRPC"):
        _feature_query_for_source(descriptor, Query())


def test_result_to_arrow_attaches_verification_metadata() -> None:
    pytest.importorskip("pyarrow")
    feature = QueryFeature(id=1, properties={"name": "alpha"}, geometry={"type": "Point", "coordinates": [1.0, 2.0]})
    verification = ReadVerification(expected=1, received=1, duplicates=0, changed_during_read=False, complete=True)
    result = Result(source_id="0", protocol="geoservices-feature-service", features=(feature,), verification=verification)

    table = result_to_arrow(result)
    assert table.schema.metadata is not None
    decoded = json.loads(table.schema.metadata[_VERIFICATION_METADATA_KEY].decode("utf-8"))
    assert decoded == {
        "changed_during_read": False,
        "complete": True,
        "duplicates": 0,
        "expected": 1,
        "received": 1,
    }


def test_result_to_arrow_attaches_verification_on_empty_and_changed_results() -> None:
    pytest.importorskip("pyarrow")
    empty_verification = ReadVerification(expected=0, received=0, duplicates=0, changed_during_read=False, complete=True)
    empty_result: Result[QueryFeature] = Result(
        source_id="0", protocol="odata", features=(), verification=empty_verification
    )
    empty_table = result_to_arrow(empty_result)
    assert empty_table.schema.metadata is not None
    assert json.loads(empty_table.schema.metadata[_VERIFICATION_METADATA_KEY].decode("utf-8"))["complete"] is True

    changed = ReadVerification(expected=2, received=3, duplicates=1, changed_during_read=True, complete=False)
    changed_result = Result(
        source_id="0",
        protocol="odata",
        features=(QueryFeature(id=1, properties={"name": "a"}, geometry=None),),
        verification=changed,
    )
    changed_table = result_to_arrow(changed_result)
    assert changed_table.schema.metadata is not None
    assert json.loads(changed_table.schema.metadata[_VERIFICATION_METADATA_KEY].decode("utf-8")) == {
        "changed_during_read": True,
        "complete": False,
        "duplicates": 1,
        "expected": 2,
        "received": 3,
    }


def test_result_to_arrow_omits_verification_metadata_when_unverified() -> None:
    pytest.importorskip("pyarrow")
    result = Result(
        source_id="0",
        protocol="odata",
        features=(QueryFeature(id=1, properties={"name": "a"}, geometry=None),),
    )
    table = result_to_arrow(result)
    assert _VERIFICATION_METADATA_KEY not in (table.schema.metadata or {})
