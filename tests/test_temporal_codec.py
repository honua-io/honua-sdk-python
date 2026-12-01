"""Validation and malformed-response tests for the temporal codec."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, cast

import pytest

from honua_sdk.protocols._temporal_codec import (
    build_as_of_params,
    build_diff_params,
    build_execute_body,
    build_plan_body,
    build_timeline_params,
    checkpoint_body,
    layer_path,
    parse_as_of,
    parse_capability,
    parse_diff,
    parse_rollback_job,
    parse_rollback_plan,
    parse_timeline,
    plan_layer,
    timeline_suffix,
)
from honua_sdk.protocols._temporal_models import (
    HonuaTemporalError,
    ResolvedTemporalCheckpoint,
    TemporalAsOfQuery,
    TemporalCheckpoint,
    TemporalDiffQuery,
    TemporalLayerRef,
    TemporalPage,
    TemporalRollbackApproval,
    TemporalRollbackPlan,
)


def _valid_plan() -> TemporalRollbackPlan:
    return TemporalRollbackPlan(
        service_id="parks",
        layer_id=0,
        target_checkpoint=ResolvedTemporalCheckpoint("Generation", None, 10),
        current_generation=20,
        state="Supported",
        affected_feature_count=1,
        validation_findings=(),
        compatibility_findings=(),
        requires_approval=False,
    )


def test_layer_and_feature_validation() -> None:
    with pytest.raises(HonuaTemporalError, match="TemporalLayerRef"):
        layer_path(cast(Any, "parks"), "capabilities")
    with pytest.raises(HonuaTemporalError, match="service_id"):
        layer_path(TemporalLayerRef("   ", 0), "capabilities")
    with pytest.raises(HonuaTemporalError, match="layer_id"):
        layer_path(TemporalLayerRef("parks", -1), "capabilities")
    with pytest.raises(HonuaTemporalError, match="layer_id"):
        layer_path(TemporalLayerRef("parks", True), "capabilities")
    with pytest.raises(HonuaTemporalError, match="feature_id"):
        timeline_suffix(-5)


def test_as_of_and_page_validation() -> None:
    assert build_as_of_params(None) == {}
    assert build_as_of_params(TemporalAsOfQuery(timestamp=" 2026-05-01T00:00:00Z ")) == {
        "timestamp": "2026-05-01T00:00:00Z"
    }
    assert build_timeline_params(None) == {}

    with pytest.raises(HonuaTemporalError, match="TemporalAsOfQuery"):
        build_as_of_params(cast(Any, {}))
    with pytest.raises(HonuaTemporalError, match="not both"):
        build_as_of_params(TemporalAsOfQuery(generation=1, timestamp="2026-05-01T00:00:00Z"))
    with pytest.raises(HonuaTemporalError, match="timestamp"):
        build_as_of_params(TemporalAsOfQuery(timestamp="   "))
    with pytest.raises(HonuaTemporalError, match="generation"):
        build_as_of_params(TemporalAsOfQuery(generation=-1))
    with pytest.raises(HonuaTemporalError, match="limit"):
        build_as_of_params(TemporalAsOfQuery(limit=0))
    with pytest.raises(HonuaTemporalError, match="TemporalPage"):
        build_timeline_params(cast(Any, {}))
    with pytest.raises(HonuaTemporalError, match="limit"):
        build_timeline_params(TemporalPage(limit=False))
    with pytest.raises(HonuaTemporalError, match="cursor"):
        build_timeline_params(TemporalPage(cursor=""))


def test_checkpoint_and_diff_validation() -> None:
    ts = TemporalCheckpoint.at_timestamp(datetime(2026, 5, 1, tzinfo=UTC))
    assert checkpoint_body(ts) == {"kind": "Timestamp", "value": "2026-05-01T00:00:00+00:00"}
    assert checkpoint_body(TemporalCheckpoint.at_timestamp("2026-05-01T00:00:00Z")) == {
        "kind": "Timestamp",
        "value": "2026-05-01T00:00:00Z",
    }
    assert build_plan_body(TemporalCheckpoint.at_generation(5)) == {
        "checkpoint": {"kind": "Generation", "generation": 5}
    }
    assert build_diff_params(TemporalDiffQuery(from_checkpoint=ts)) == {"from": "Timestamp:2026-05-01T00:00:00+00:00"}

    with pytest.raises(HonuaTemporalError, match="TemporalCheckpoint"):
        checkpoint_body(cast(Any, "10"))
    with pytest.raises(HonuaTemporalError, match="Unrecognized checkpoint kind"):
        checkpoint_body(TemporalCheckpoint(cast(Any, "Unknown"), value="x"))
    with pytest.raises(HonuaTemporalError, match="not 'value'"):
        checkpoint_body(TemporalCheckpoint("Generation", value="5", generation=5))
    with pytest.raises(HonuaTemporalError, match="generation"):
        checkpoint_body(TemporalCheckpoint("Generation", generation=None))
    with pytest.raises(HonuaTemporalError, match="not 'generation'"):
        checkpoint_body(TemporalCheckpoint("Named", value="r1", generation=1))
    with pytest.raises(HonuaTemporalError, match="non-empty 'value'"):
        checkpoint_body(TemporalCheckpoint("Named", value="  "))
    with pytest.raises(HonuaTemporalError, match="TemporalDiffQuery"):
        build_diff_params(cast(Any, {}))


def test_execute_body_and_plan_layer_validation() -> None:
    plan = _valid_plan()
    assert plan_layer(plan) == TemporalLayerRef("parks", 0)

    with pytest.raises(HonuaTemporalError, match="TemporalRollbackPlan"):
        plan_layer(cast(Any, {}))
    with pytest.raises(HonuaTemporalError, match="TemporalRollbackPlan"):
        build_execute_body(cast(Any, {}), TemporalRollbackApproval())
    with pytest.raises(HonuaTemporalError, match="TemporalRollbackApproval"):
        build_execute_body(plan, cast(Any, True))
    with pytest.raises(HonuaTemporalError, match="reason"):
        build_execute_body(plan, TemporalRollbackApproval(reason=cast(Any, 123)))


def test_malformed_response_errors() -> None:
    with pytest.raises(HonuaTemporalError, match="'deferred'"):
        parse_capability({})
    with pytest.raises(HonuaTemporalError, match="'serviceId'"):
        parse_capability({"deferred": {}})
    with pytest.raises(HonuaTemporalError, match="'layerId'"):
        parse_capability({"serviceId": "p", "layerId": True, "deferred": {}})
    with pytest.raises(HonuaTemporalError, match="'supportsHistory'"):
        parse_capability({"serviceId": "p", "layerId": 0, "supportsHistory": "yes", "deferred": {}})
    with pytest.raises(HonuaTemporalError, match="'features'"):
        parse_as_of(
            {
                "serviceId": "p",
                "layerId": 0,
                "requestedCursorKind": "Generation",
                "resolvedGeneration": 1,
                "currentGeneration": 1,
                "features": ["bad"],
            }
        )
    with pytest.raises(HonuaTemporalError, match="'changedAt'"):
        parse_as_of(
            {
                "serviceId": "p",
                "layerId": 0,
                "requestedCursorKind": "Generation",
                "resolvedGeneration": 1,
                "currentGeneration": 1,
                "features": [{"objectId": 1, "operation": "Insert", "changedAt": "not-a-date"}],
            }
        )
    with pytest.raises(HonuaTemporalError, match="'classes'"):
        parse_diff(
            {
                "serviceId": "p",
                "layerId": 0,
                "from": {"kind": "Generation", "generation": 1},
                "to": {"kind": "Generation", "generation": 2},
                "summary": {"added": 0, "removed": 0, "attributeChanged": 0, "geometryChanged": 0, "total": 0},
                "changes": [{"objectId": 1, "primaryClass": "Added", "classes": [123]}],
            }
        )
    with pytest.raises(HonuaTemporalError, match="'revisions'"):
        parse_timeline({"serviceId": "p", "layerId": 0, "objectId": 1, "currentGeneration": 2, "revisions": "bad"})
    with pytest.raises(HonuaTemporalError, match="'validationFindings'"):
        parse_rollback_plan(
            {
                "serviceId": "p",
                "layerId": 0,
                "targetCheckpoint": {"kind": "Generation", "generation": 1},
                "currentGeneration": 2,
                "state": "Supported",
                "affectedFeatureCount": 1,
                "validationFindings": "bad",
            }
        )
    with pytest.raises(HonuaTemporalError, match="'jobId'"):
        parse_rollback_job({"jobId": 5})
