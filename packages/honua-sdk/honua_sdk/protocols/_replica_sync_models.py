"""Data models and errors for Honua Offline Sync and Replica Lifecycle."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, TypedDict

from honua_sdk._masked_printing import print_without_credentials
from honua_sdk.errors import HonuaError

ReplicaSyncModel = Literal["perReplica", "perLayer", "none"]
ReplicaSyncDirection = Literal["download", "upload", "bidirectional"]
ReplicaConflictHandling = Literal["lastWriteWins", "manualReview"]
LocalEditOperation = Literal["add", "update", "delete"]
LocalConflictStatus = Literal["open", "resolved"]
LocalConflictChoice = Literal["keep_client", "keep_server"]

MAX_GRPC_REPLICA_PAGE_SIZE = 500
GRPC_DOWNLOAD_REPLICA_PAGE_METHOD = "/geospatial.v1.FeatureService/DownloadReplicaPage"


class PushEditsOptions(TypedDict, total=False):
    """Keyword arguments of ``push_edits`` that change what the server does with an edit."""

    conflict_handling: ReplicaConflictHandling


class HonuaReplicaSyncError(HonuaError):
    """Typed client-boundary validation, store, or response failure for replica sync."""


@dataclass(frozen=True, slots=True)
class ReplicaLayerServerGen:
    """Server generation cursor for one layer in a replica."""

    layer_id: int
    server_gen: int
    server_sib_gen: int = 0


@dataclass(frozen=True, slots=True)
class ReplicaLayerInfo:
    """Layer metadata and initial feature rows returned by ``createReplica``."""

    layer_id: int
    server_gen: int
    features: tuple[Mapping[str, Any], ...] = ()
    spatial_reference: Mapping[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class ReplicaSummary:
    """Replica entry returned by ``GET /FeatureServer/replicas``."""

    replica_id: str
    replica_name: str
    last_sync_date: int | None = None


@dataclass(frozen=True, slots=True)
class ReplicaInfoLayer:
    """Per-layer query scope stored on a registered replica."""

    layer_id: int
    query_option: str = "all"
    use_geometry: bool = True
    include_related: bool = False
    where: str = ""


@dataclass(frozen=True, slots=True)
class ReplicaInfo:
    """Detailed replica descriptor returned by ``GET /FeatureServer/replicas/{replicaId}``."""

    replica_id: str
    replica_name: str
    sync_model: str
    replica_server_gen: int | None = None
    layer_server_gens: tuple[ReplicaLayerServerGen, ...] = ()
    creation_date: int = 0
    last_sync_date: int = 0
    layers: tuple[ReplicaInfoLayer, ...] = ()


@dataclass(frozen=True, slots=True)
class CreateReplicaOptions:
    """Parameters for ``POST /FeatureServer/createReplica``."""

    replica_name: str
    layers: Sequence[int] | str | None = None
    geometry: Mapping[str, Any] | str | None = None
    geometry_type: str | None = None
    in_sr: int | None = None
    replica_sr: int | None = None
    layer_queries: Mapping[str, Mapping[str, Any]] | None = None
    return_attachments: bool = False
    sync_model: ReplicaSyncModel = "perReplica"
    data_format: str = "json"


@dataclass(frozen=True, slots=True)
class CreateReplicaResult:
    """Response from ``POST /FeatureServer/createReplica``."""

    replica_id: str | None
    replica_name: str
    sync_model: str
    server_gen: int | None = None
    creation_date: int = 0
    transport_type: str | None = None
    response_type: str | None = None
    layers: tuple[ReplicaLayerInfo, ...] = ()
    layer_server_gens: tuple[ReplicaLayerServerGen, ...] = ()
    exceeded_transfer_limit: bool = False
    replica_sr: int | None = None


@dataclass(frozen=True, slots=True)
class ReplicaLayerChanges:
    """Delta summary and feature payload for one layer in extract/sync responses."""

    layer_id: int
    adds: int = 0
    updates: int = 0
    deletes: int = 0
    spatial_reference: Mapping[str, Any] | None = None
    add_features: tuple[Mapping[str, Any], ...] = ()
    update_features: tuple[Mapping[str, Any], ...] = ()
    delete_ids: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class ExtractChangesOptions:
    """Parameters for ``POST /FeatureServer/extractChanges``."""

    replica_id: str | None = None
    layers: Sequence[int] | str | None = None
    layer_server_gens: Sequence[ReplicaLayerServerGen] = ()
    return_ids_only: bool = False
    return_inserts: bool = True
    return_updates: bool = True
    return_deletes: bool = True


@dataclass(frozen=True, slots=True)
class ExtractChangesResult:
    """Response from ``POST /FeatureServer/extractChanges``.

    ``full_resync_required`` says that the changes are a complete copy that replaces
    earlier downloads, because the changes asked for are gone from the server.
    """

    success: bool
    replica_id: str | None = None
    server_gen: int = 0
    min_server_gen: int = 0
    max_server_gen: int = 0
    transport_type: str | None = None
    response_type: str | None = None
    layer_changes: tuple[ReplicaLayerChanges, ...] = ()
    layer_server_gens: tuple[ReplicaLayerServerGen, ...] = ()
    exceeded_transfer_limit: bool = False
    full_resync_required: bool = False


@dataclass(frozen=True, slots=True)
class ReplicaLayerEdits:
    """Client edit batch for one layer during replica upload or bidirectional sync."""

    layer_id: int
    adds: Sequence[Mapping[str, Any]] = ()
    updates: Sequence[Mapping[str, Any]] = ()
    delete_ids: Sequence[int] = ()


@dataclass(frozen=True, slots=True)
class ReplicaConflictRecord:
    """Conflict emitted by ``synchronizeReplica`` or persisted in ``LocalReplicaStore``.

    A conflict in a store carries both sides. ``client_edit`` is the edit of this replica.
    ``server_feature`` holds the ``attributes`` and ``geometry`` of the server's row, which
    the next download delivers: until then ``server_deleted`` is ``None``. After it,
    ``server_deleted`` says whether the server has deleted the feature.
    """

    layer_id: int
    object_id: int
    conflict_type: int | str
    applied: bool = False
    edit_index: int = 0
    conflict_id: str | None = None
    status: LocalConflictStatus = "open"
    resolution: str | None = None
    details: Mapping[str, Any] = field(default_factory=dict)
    client_edit: LocalEditDraft | None = None
    server_feature: Mapping[str, Any] | None = None
    server_deleted: bool | None = None


@dataclass(frozen=True, slots=True)
class SynchronizeReplicaOptions:
    """Parameters for ``POST /FeatureServer/synchronizeReplica``."""

    replica_id: str
    sync_direction: ReplicaSyncDirection = "download"
    edits: Sequence[ReplicaLayerEdits] = ()
    replica_server_gen: int | None = None
    layer_server_gens: Sequence[ReplicaLayerServerGen] = ()
    rollback_on_failure: bool = True
    return_ids_for_adds: bool = False
    conflict_handling: ReplicaConflictHandling = "lastWriteWins"
    edits_upload_id: str | None = None
    idempotency_key: str | None = None


@dataclass(frozen=True, slots=True)
class SynchronizeReplicaResult:
    """Response from ``POST /FeatureServer/synchronizeReplica``.

    ``full_resync_required`` says that ``edits`` are a complete copy that replaces
    earlier downloads, because the changes asked for are gone from the server.

    ``rejected_edits`` holds the queued edits that a push of the queue left unapplied, each
    with its ``rejection``.
    """

    success: bool
    replica_id: str | None = None
    sync_direction: str = "download"
    server_gen: int | None = None
    edits: tuple[ReplicaLayerChanges, ...] = ()
    layer_server_gens: tuple[ReplicaLayerServerGen, ...] = ()
    applied_adds: int | None = None
    applied_updates: int | None = None
    applied_deletes: int | None = None
    edit_results: tuple[Mapping[str, Any], ...] = ()
    conflicts: tuple[ReplicaConflictRecord, ...] = ()
    exceeded_transfer_limit: bool = False
    full_resync_required: bool = False
    rejected_edits: tuple[PendingLocalEdit, ...] = ()


@dataclass(frozen=True, slots=True)
class ReplicaPageRequest:
    """Request for gRPC ``geospatial.v1.FeatureService/DownloadReplicaPage``."""

    service_id: str
    layer_id: int
    checkpoint: str | None = None
    page_token: str | None = None
    page_size: int = 100


@dataclass(frozen=True, slots=True)
class ReplicaPageFeature:
    """Normalized feature row decoded from a gRPC ``DownloadReplicaPageResponse``."""

    object_id: int
    attributes: Mapping[str, Any] = field(default_factory=dict)
    geometry: Mapping[str, Any] | None = None
    global_id: str | None = None


@dataclass(frozen=True, slots=True)
class ReplicaPageResponse:
    """Decoded page returned by gRPC ``DownloadReplicaPage``."""

    upserts: tuple[ReplicaPageFeature, ...] = ()
    deleted_object_ids: tuple[int, ...] = ()
    next_page_token: str | None = None
    checkpoint: str | None = None
    spatial_reference: Mapping[str, Any] | None = None

    @property
    def is_complete(self) -> bool:
        """Whether this page concludes the current snapshot or delta sequence."""
        return self.next_page_token is None


#: The ``replica_sr`` of a replica from a database file that did not record which one was asked for.
UNRECORDED_REPLICA_SR = 0


@dataclass(frozen=True, slots=True)
class LocalReplicaState:
    """Persisted metadata and resumable sync tokens for an offline replica.

    ``is_partial`` says that the server cut the first copy short. The first
    ``pull_changes()`` that completes delivers the features that are missing.
    ``replica_sr`` is ``None`` when the geometries are in the system of each layer, and ``0`` when
    the database file is from a release that did not record it.
    """

    replica_id: str
    service_id: str
    replica_name: str
    sync_model: str = "perReplica"
    server_gen: int | None = None
    checkpoint: str | None = None
    page_token: str | None = None
    layer_server_gens: Mapping[int, int] = field(default_factory=dict)
    updated_at: int = 0
    replica_sr: int | None = None
    is_partial: bool = False


@dataclass(frozen=True, slots=True)
class LocalFeatureRecord:
    """Feature cached inside ``LocalReplicaStore``."""

    replica_id: str
    layer_id: int
    object_id: int
    attributes: Mapping[str, Any]
    geometry: Mapping[str, Any] | None = None
    global_id: str | None = None


@dataclass(frozen=True, slots=True)
class PendingLocalEdit:
    """Queued offline edit.

    ``rejection`` says why the server did not apply the edit. A rejected edit stays
    in the queue and is not sent again until it is requeued.

    ``outcome_unknown`` says that this edit, or an earlier one to the same feature, was
    sent too long ago to repeat it safely and may already be applied.
    """

    edit_id: int
    replica_id: str
    layer_id: int
    operation: LocalEditOperation
    object_id: int | None = None
    payload: Mapping[str, Any] | None = None
    created_at: int = 0
    rejection: str | None = None
    outcome_unknown: bool = False


@dataclass(frozen=True, slots=True)
class LocalEditDraft:
    """Input describing an offline edit to queue in ``LocalReplicaStore``.

    ``payload`` holds ``attributes``, ``geometry`` or both. ``object_id`` names the feature
    of an update or delete. An add may carry a negative ``object_id``, which later edits
    use to name the new feature until the server has given it an object ID.

    A geometry that states no ``spatialReference`` is in the one of the stored feature that
    the edit changes, or else in the ``replica_sr`` of the replica. A replica without one is
    in the coordinates of the layer.
    """

    layer_id: int
    operation: LocalEditOperation
    object_id: int | None = None
    payload: Mapping[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class LocalConflictResolution:
    """The side of a stored conflict to keep: the edit of this replica or the server's row."""

    layer_id: int
    object_id: int
    resolution: LocalConflictChoice


@print_without_credentials
@dataclass(frozen=True, slots=True)
class ReplicaGrpcOptions:
    """Call options for gRPC ``DownloadReplicaPage`` invocations."""

    metadata: Sequence[tuple[str, str]] | None = None
    timeout: float | None = None


@dataclass(frozen=True, slots=True)
class ReplicaGrpcSyncOptions:
    """Configuration for multi-page resumable gRPC sync into ``LocalReplicaStore``."""

    layer_id: int
    page_size: int = 100
    grpc_options: ReplicaGrpcOptions | None = None
    server_namespace: str | None = None

