"""Data models and errors for Honua temporal data history."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from honua_sdk.errors import HonuaError

TemporalCheckpointKind = Literal[
    "Generation",
    "Timestamp",
    "Transaction",
    "Release",
    "Job",
    "EditSession",
    "Named",
]
ROLLBACK_STATE_SUPPORTED = "Supported"


class HonuaTemporalError(HonuaError):
    """Typed client-boundary validation or response failure for temporal operations."""


@dataclass(frozen=True, slots=True)
class TemporalLayerRef:
    """Service id and layer id addressing one temporal layer."""

    service_id: str
    layer_id: int


@dataclass(frozen=True, slots=True)
class TemporalCheckpoint:
    """Requested point in a layer's history, resolved to a generation by the server."""

    kind: TemporalCheckpointKind
    value: str | None = None
    generation: int | None = None

    @classmethod
    def at_generation(cls, generation: int) -> TemporalCheckpoint:
        """Checkpoint at an explicit change-tracking generation."""
        return cls("Generation", generation=generation)

    @classmethod
    def at_timestamp(cls, timestamp: datetime | str) -> TemporalCheckpoint:
        """Checkpoint at an ISO-8601 instant."""
        text = timestamp.isoformat() if isinstance(timestamp, datetime) else timestamp
        return cls("Timestamp", value=text)

    @classmethod
    def named(cls, name: str) -> TemporalCheckpoint:
        """Checkpoint at a named marker."""
        return cls("Named", value=name)


@dataclass(frozen=True, slots=True)
class TemporalAsOfQuery:
    """Cursor and page size for an as-of read; omit cursors for current state."""

    generation: int | None = None
    timestamp: datetime | str | None = None
    limit: int | None = None


@dataclass(frozen=True, slots=True)
class TemporalPage:
    """Page size and opaque continuation cursor for paged temporal reads."""

    limit: int | None = None
    cursor: str | None = None


@dataclass(frozen=True, slots=True)
class TemporalDiffQuery:
    """Checkpoint window and paging for a layer diff; omitting ``to_checkpoint`` diffs to current."""

    from_checkpoint: TemporalCheckpoint
    to_checkpoint: TemporalCheckpoint | None = None
    page: TemporalPage | None = None


@dataclass(frozen=True, slots=True)
class TemporalRollbackApproval:
    """Explicit operator confirmation required to execute a rollback plan."""

    reason: str | None = None


@dataclass(frozen=True, slots=True)
class TemporalDeferredCapabilities:
    """History primitives beyond as-of reads that the layer supports."""

    supports_diff: bool
    supports_timeline: bool
    supports_attribution: bool
    supports_rollback: bool


@dataclass(frozen=True, slots=True)
class TemporalCapability:
    """Whether a layer supports temporal history and which primitives back it."""

    service_id: str
    layer_id: int
    layer_name: str | None
    supports_history: bool
    supports_as_of: bool
    temporal_column: str | None
    cursor_kind: str
    current_generation: int | None
    deferred: TemporalDeferredCapabilities


@dataclass(frozen=True, slots=True)
class TemporalFeatureState:
    """Collapsed net state of one feature as of the resolved generation."""

    object_id: int
    operation: str
    changed_at: datetime
    attributes: Mapping[str, Any] | None


@dataclass(frozen=True, slots=True)
class TemporalAsOfResult:
    """Collapsed feature changes for a layer as of a generation cursor."""

    service_id: str
    layer_id: int
    requested_cursor_kind: str
    resolved_generation: int
    current_generation: int
    features: tuple[TemporalFeatureState, ...]


@dataclass(frozen=True, slots=True)
class ResolvedTemporalCheckpoint:
    """Checkpoint as requested, plus the generation the server resolved it to."""

    kind: str
    value: str | None
    generation: int


@dataclass(frozen=True, slots=True)
class TemporalAttribution:
    """Who or what produced a change, subject to server-side masking."""

    actor: str | None
    source: str
    operation: str | None
    source_id: str | None


@dataclass(frozen=True, slots=True)
class TemporalFieldChange:
    """Old and new value of one attribute field; values are withheld when ``masked``."""

    field: str
    old_value: Any
    new_value: Any
    masked: bool


@dataclass(frozen=True, slots=True)
class TemporalFeatureDiff:
    """Classified change for one feature between two checkpoints."""

    object_id: int
    primary_class: str
    classes: tuple[str, ...]
    geometry_changed: bool
    field_changes: tuple[TemporalFieldChange, ...]
    attribution: TemporalAttribution | None


@dataclass(frozen=True, slots=True)
class TemporalDiffSummary:
    """Change counts across the full diff window."""

    added: int
    removed: int
    attribute_changed: int
    geometry_changed: int
    total: int


@dataclass(frozen=True, slots=True)
class TemporalDiffResult:
    """One page of classified feature changes between two checkpoints."""

    service_id: str
    layer_id: int
    from_checkpoint: ResolvedTemporalCheckpoint
    to_checkpoint: ResolvedTemporalCheckpoint
    summary: TemporalDiffSummary
    changes: tuple[TemporalFeatureDiff, ...]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class TemporalRevision:
    """One revision in a feature's timeline."""

    generation: int
    operation: str
    changed_at: datetime
    attribution: TemporalAttribution | None


@dataclass(frozen=True, slots=True)
class TemporalTimeline:
    """One page of a feature's revision timeline."""

    service_id: str
    layer_id: int
    object_id: int
    current_generation: int
    revisions: tuple[TemporalRevision, ...]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class TemporalRollbackFinding:
    """Validation or compatibility finding raised while planning a rollback."""

    code: str
    severity: str
    message: str


@dataclass(frozen=True, slots=True)
class TemporalRollbackPlan:
    """Server-computed rollback plan; pass it to ``execute_rollback`` to run it."""

    service_id: str
    layer_id: int
    target_checkpoint: ResolvedTemporalCheckpoint
    current_generation: int
    state: str
    affected_feature_count: int
    validation_findings: tuple[TemporalRollbackFinding, ...]
    compatibility_findings: tuple[TemporalRollbackFinding, ...]
    requires_approval: bool

    @property
    def is_executable(self) -> bool:
        """Whether the server reported this plan as runnable automatically."""
        return self.state == ROLLBACK_STATE_SUPPORTED


@dataclass(frozen=True, slots=True)
class TemporalRollbackJob:
    """Handle for an accepted forward corrective rollback job."""

    job_id: str
    service_id: str
    layer_id: int
    target_checkpoint: ResolvedTemporalCheckpoint
    status: str
