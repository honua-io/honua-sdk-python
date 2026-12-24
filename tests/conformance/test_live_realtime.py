"""A live feature stream goes on with a subscription whose baseline the server cut short."""

from __future__ import annotations

import anyio
import pytest

from honua_sdk import AsyncHonuaClient
from honua_sdk.realtime import FeatureChangeEvent, SnapshotEndEvent, StreamStatusEvent, SubscriptionFilter
from live_layers import LARGE_LAYER, SCRATCH_LAYER, client_options
from scripts._conformance import ConformanceTarget

pytestmark = [pytest.mark.integration, pytest.mark.conformance, pytest.mark.anyio]

#: The seed wrote far more changes than the server keeps, so this one is gone and the server sends a baseline.
_EXPIRED_CURSOR = "features:1"


async def test_changes_arrive_after_a_baseline_that_was_cut_short(conformance_target: ConformanceTarget) -> None:
    wanted = SubscriptionFilter(layer_ids=(LARGE_LAYER.number, SCRATCH_LAYER.number), cursor=_EXPIRED_CURSOR)
    added: int | None = None
    was_cut_short = False
    async with AsyncHonuaClient(conformance_target.base_url, **client_options(conformance_target)) as client:
        layer = client.layer(SCRATCH_LAYER.service_id, SCRATCH_LAYER.index)
        try:
            with anyio.fail_after(60):
                async with client.feature_stream(transport="websocket") as stream:
                    await stream.subscribe(wanted, subscription_id="large")
                    async for event in stream:
                        if isinstance(event, SnapshotEndEvent):
                            was_cut_short = not event.complete
                        elif isinstance(event, StreamStatusEvent) and event.status == "error":
                            edit = {"attributes": {"name": "after the baseline", "status": "active"}, "geometry": {"x": 0, "y": 0}}
                            (result,) = (await layer.apply_edits(adds=[edit])).add_results
                            added = int(result.object_id)
                        elif isinstance(event, FeatureChangeEvent) and event.subscription_id == "large":
                            assert event.object_id == added
                            break
        finally:
            if added is not None:
                assert (await layer.apply_edits(deletes=[added])).all_succeeded
    assert was_cut_short
