"""Offline Sync & Replica Lifecycle protocol clients for Honua Server."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterable, Iterator, Sequence
from dataclasses import replace
from typing import Any, Unpack

from honua_sdk._async_page_walker import walk_pages_async
from honua_sdk._client_protocol import SupportsAsyncRequest, SupportsSyncRequest, client_base_url
from honua_sdk._page_walk import PagePosition, PageReading, PageWindow
from honua_sdk._page_walker import walk_pages
from honua_sdk.errors import HonuaHttpError
from honua_sdk.models import ServiceAddress

from ._base import _AsyncProtocol, _SyncProtocol
from ._replica_conflicts import with_sent_edits
from ._replica_downloads import PullWindows, continuing_download, download_position
from ._replica_edit_rules import with_success_only_if_all_applied
from ._replica_grpc_codec import (
    grpc_call_kwargs,
    lost_position,
    make_unary_replica_callable,
    next_grpc_page_request,
    replica_page_reading,
    resumable_states,
    validate_replica_page_request,
)
from ._replica_push import QueuePush, record_refusal
from ._replica_store import LocalReplicaStore
from ._replica_sync_codec import (
    build_create_replica_form,
    build_extract_changes_form,
    build_synchronize_form,
    encode_replica_id_segment,
    parse_create_replica,
    parse_extract_changes,
    parse_object_id_field,
    parse_replica_info,
    parse_replica_summaries,
    parse_synchronize_replica,
    requested_layer_ids,
    require_conflict_handling,
    require_replica_id,
    require_unregistered,
    resolve_replica_service_path,
)
from ._replica_sync_models import (
    GRPC_DOWNLOAD_REPLICA_PAGE_METHOD,
    MAX_GRPC_REPLICA_PAGE_SIZE,
    CreateReplicaOptions,
    CreateReplicaResult,
    ExtractChangesOptions,
    ExtractChangesResult,
    HonuaReplicaSyncError,
    LocalConflictChoice,
    LocalConflictResolution,
    LocalConflictStatus,
    LocalEditDraft,
    LocalEditOperation,
    LocalFeatureRecord,
    LocalReplicaState,
    PendingLocalEdit,
    PushEditsOptions,
    ReplicaConflictHandling,
    ReplicaConflictRecord,
    ReplicaGrpcOptions,
    ReplicaGrpcSyncOptions,
    ReplicaInfo,
    ReplicaInfoLayer,
    ReplicaLayerChanges,
    ReplicaLayerEdits,
    ReplicaLayerInfo,
    ReplicaLayerServerGen,
    ReplicaPageFeature,
    ReplicaPageRequest,
    ReplicaPageResponse,
    ReplicaSummary,
    ReplicaSyncDirection,
    ReplicaSyncModel,
    SynchronizeReplicaOptions,
    SynchronizeReplicaResult,
)
from ._replica_uploads import QueuedUpload

__all__ = [
    "GRPC_DOWNLOAD_REPLICA_PAGE_METHOD",
    "MAX_GRPC_REPLICA_PAGE_SIZE",
    "AsyncReplicaSyncClient",
    "CreateReplicaOptions",
    "CreateReplicaResult",
    "ExtractChangesOptions",
    "ExtractChangesResult",
    "HonuaReplicaSyncError",
    "LocalConflictChoice",
    "LocalConflictResolution",
    "LocalConflictStatus",
    "LocalEditDraft",
    "LocalEditOperation",
    "LocalFeatureRecord",
    "LocalReplicaState",
    "LocalReplicaStore",
    "PendingLocalEdit",
    "QueuedUpload",
    "ReplicaConflictHandling",
    "ReplicaConflictRecord",
    "ReplicaGrpcOptions",
    "ReplicaGrpcSyncOptions",
    "ReplicaInfo",
    "ReplicaInfoLayer",
    "ReplicaLayerChanges",
    "ReplicaLayerEdits",
    "ReplicaLayerInfo",
    "ReplicaLayerServerGen",
    "ReplicaPageFeature",
    "ReplicaPageRequest",
    "ReplicaPageResponse",
    "ReplicaSummary",
    "ReplicaSyncClient",
    "ReplicaSyncDirection",
    "ReplicaSyncModel",
    "SynchronizeReplicaOptions",
    "SynchronizeReplicaResult",
]


def _service_label(service_id: str | ServiceAddress) -> str:
    return service_id.url if isinstance(service_id, ServiceAddress) else service_id


def _explicit_push_options(
    replica_id: str,
    edits: Sequence[ReplicaLayerEdits],
    store: LocalReplicaStore | None,
) -> SynchronizeReplicaOptions:
    state = store.get_replica(replica_id) if store is not None else None
    return SynchronizeReplicaOptions(
        replica_id=replica_id,
        sync_direction="upload",
        edits=edits,
        replica_server_gen=download_position(state) if state is not None else None,
    )


def _conflict_handling(options: PushEditsOptions) -> ReplicaConflictHandling:
    unexpected = sorted(set(options) - {"conflict_handling"})
    if unexpected:
        raise TypeError(f"Unexpected keyword argument {unexpected[0]!r}")
    return require_conflict_handling(options.get("conflict_handling", "lastWriteWins"))


def _init_grpc_state(
    service_key: tuple[str, str],
    store: LocalReplicaStore,
    options: ReplicaGrpcSyncOptions,
) -> tuple[str, LocalReplicaState]:
    server_origin, service_id = service_key
    namespace = (options.server_namespace or server_origin).strip().rstrip("/")
    replica_id = f"grpc:{namespace}:{service_id}:{options.layer_id}"
    state = store.get_replica(replica_id) or store.save_replica(
        LocalReplicaState(replica_id=replica_id, service_id=service_id, replica_name=replica_id)
    )
    return replica_id, state


# gen_sync: begin ReplicaSyncClient from AsyncReplicaSyncClient
# AUTO-GENERATED from AsyncReplicaSyncClient by scripts/gen_sync.py — do not edit by hand.
class ReplicaSyncClient(_SyncProtocol):
    """Synchronous client for Honua FeatureServer offline replica lifecycle and sync."""

    def __init__(self, client: SupportsSyncRequest, service_id: str | ServiceAddress) -> None:
        super().__init__(client)
        self.service_id = service_id
        self.path = resolve_replica_service_path(service_id, base_url=str(client_base_url(client)))

    def list_replicas(self) -> tuple[ReplicaSummary, ...]:
        """List replicas registered on the service."""
        payload = self._json("GET", f"{self.path}/replicas", params={"f": "json", "returnLastSyncDate": "true"})
        return parse_replica_summaries(payload)

    def get_replica(self, replica_id: str) -> ReplicaInfo:
        """Fetch metadata and generation cursors for a registered replica."""
        segment = encode_replica_id_segment(replica_id)
        return parse_replica_info(self._json("GET", f"{self.path}/replicas/{segment}", params={"f": "json"}))

    def create_replica(
        self,
        options: CreateReplicaOptions,
        store: LocalReplicaStore | None = None,
    ) -> CreateReplicaResult:
        """Create and register a replica; optionally persist its initial snapshot to ``store``."""
        form = build_create_replica_form(options)
        object_id_fields = self._object_id_fields(requested_layer_ids(options)) if store is not None else {}
        reply = parse_create_replica(self._json("POST", f"{self.path}/createReplica", data=form))
        result = replace(reply, replica_sr=options.replica_sr)
        if store is not None:
            unread = [layer.layer_id for layer in result.layers if layer.layer_id not in object_id_fields]
            object_id_fields.update(self._object_id_fields(unread))
            store.apply_create_replica(_service_label(self.service_id), result, object_id_fields)
        return result

    def _object_id_fields(self, layer_ids: Iterable[int]) -> dict[int, str]:
        return {
            layer_id: parse_object_id_field(
                layer_id, self._json("GET", f"{self.path}/{layer_id}", params={"f": "json"})
            )
            for layer_id in layer_ids
        }

    def _store_object_id_fields(
        self, replica_id: str, layer_ids: Iterable[int], store: LocalReplicaStore
    ) -> None:
        unknown = [layer_id for layer_id in layer_ids if store.object_id_field(replica_id, layer_id) is None]
        store.set_object_id_fields(replica_id, self._object_id_fields(unknown))

    def extract_changes(self, options: ExtractChangesOptions) -> ExtractChangesResult:
        """Extract delta changes for a replica or explicit layer generation cursors."""
        form = build_extract_changes_form(options)
        return parse_extract_changes(self._json("POST", f"{self.path}/extractChanges", data=form))

    def synchronize(
        self,
        options: SynchronizeReplicaOptions,
        store: LocalReplicaStore | None = None,
    ) -> SynchronizeReplicaResult:
        """Execute download, upload, or bidirectional replica sync.

        The download position in ``store`` moves only when the reply is complete. When the
        reply exceeds the transfer limit, use :meth:`pull_changes` to download the rest.
        Without a ``replica_server_gen`` the download starts at the stored position, and one
        that starts later raises, because the store would miss the changes in between.
        """
        if store is not None:
            options = continuing_download(options, store.get_replica(options.replica_id))
        form = build_synchronize_form(options)
        if store is not None and options.sync_direction != "upload":
            store.begin_download(options.replica_id)
        payload = self._json(
            "POST",
            f"{self.path}/synchronizeReplica",
            data=form,
            idempotency_key=options.idempotency_key,
        )
        result = parse_synchronize_replica(payload)
        result = replace(result, conflicts=with_sent_edits(result.conflicts, options.edits))
        if store is not None and store.get_replica(options.replica_id) is not None:
            self._apply_download(options.replica_id, result, store)
        return result if result.replica_id is not None else replace(result, replica_id=options.replica_id)

    def _apply_download(
        self, replica_id: str, result: SynchronizeReplicaResult, store: LocalReplicaStore
    ) -> None:
        self._store_object_id_fields(
            replica_id, dict.fromkeys(change.layer_id for change in result.edits), store
        )
        store.apply_sync_result(replace(result, replica_id=replica_id))

    def pull_changes(self, replica_id: str, store: LocalReplicaStore | None = None) -> SynchronizeReplicaResult:
        """Download server changes for a replica, resuming from ``store`` cursors when provided.

        With a known replica in ``store``, this repeats the download until the server has no
        more changes. The stored position moves only then, so a pull that fails part way
        loses nothing and the next one starts from the same position.

        When the changes since that position are gone from the server, it sends a complete
        copy. This replaces the stored features once all of it has arrived, and the result
        states ``full_resync_required``. Queued edits stay.

        A change to a feature with a queued edit opens a conflict in ``store`` that holds both
        sides: see ``store.list_conflicts()``. After a pull that did not finish, a push with
        ``conflict_handling="manualReview"`` raises until another one does.
        """
        state = store.get_replica(replica_id) if store is not None else None
        if store is None or state is None:
            return self.synchronize(SynchronizeReplicaOptions(replica_id=replica_id), store=store)
        store.begin_download(replica_id)
        windows = PullWindows(state)
        while windows.incomplete:
            window = self.synchronize(
                SynchronizeReplicaOptions(replica_id=replica_id, replica_server_gen=windows.position)
            )
            windows.add(window)
            if not windows.is_full_copy:
                self._apply_download(replica_id, window, store)
        result = windows.merged()
        if windows.is_full_copy:
            self._apply_download(replica_id, result, store)
        return result

    def push_edits(
        self,
        replica_id: str,
        edits: Sequence[ReplicaLayerEdits] | None = None,
        store: LocalReplicaStore | None = None,
        **options: Unpack[PushEditsOptions],
    ) -> SynchronizeReplicaResult:
        """Upload local edits for a replica.

        Without ``edits``, the queue in ``store`` is uploaded. Each request keeps one
        idempotency key in ``store`` and is sent again by the next push until its outcome
        is known, so a lost reply neither drops nor repeats an edit. An edit that the server
        did not apply stays in the queue with a ``rejection`` and the edits after it are still sent.
        After 23 hours the server may have forgotten the key, so the edits stay in the queue
        with an ``outcome_unknown``. Until you resolve, requeue or discard all of these edits,
        every push lists them in ``rejected_edits`` and is not a ``success``.

        A long queue goes out in several requests that fit the server's edit limit, with the
        edits of one feature in order. With ``conflict_handling="manualReview"`` the server
        does not apply an edit to a feature that it changed since the last download, and an edit
        is not sent when a download delivered such a change after it was queued. The edit
        and the conflict stay in ``store`` until ``store.resolve_conflict()``. Explicit
        ``edits`` are one request as you built it, and the result is a ``success`` only when
        the server applied them all. To repeat them yourself, call
        :meth:`synchronize` with an ``idempotency_key`` in its options.
        """
        conflict_handling = _conflict_handling(options)
        if edits is not None:
            request = replace(
                _explicit_push_options(replica_id, edits, store), conflict_handling=conflict_handling
            )
            return with_success_only_if_all_applied(edits, self.synchronize(request, store=store))
        if store is None:
            raise HonuaReplicaSyncError("Provide edits or a LocalReplicaStore with queued pending edits.")
        push = QueuePush(replica_id, store, conflict_handling)
        self._store_object_id_fields(replica_id, push.layer_ids, store)
        while upload := push.next_upload():
            try:
                push.add(self._send_upload(upload, store))
            except HonuaHttpError as error:
                if not push.continue_after(upload, error):
                    raise
        return push.merged()

    def _send_upload(self, upload: QueuedUpload, store: LocalReplicaStore) -> SynchronizeReplicaResult:
        try:
            payload = self._json(
                "POST", f"{self.path}/synchronizeReplica", data=upload.form, idempotency_key=upload.upload_key
            )
        except HonuaHttpError as error:
            record_refusal(upload, error, store)
            raise
        result = parse_synchronize_replica(payload)
        if result.success:
            store.settle_upload(upload, result)
        else:
            store.release_upload(upload)
        return result

    def unregister_replica(self, replica_id: str, store: LocalReplicaStore | None = None) -> None:
        """Unregister a replica on the server, then delete it from ``store`` if one is given.

        Raises :class:`~honua_sdk.errors.HonuaResponseError` and leaves ``store`` as it
        was when the server does not confirm the removal.
        """
        form = {"f": "json", "replicaID": require_replica_id(replica_id)}
        require_unregistered(self._json("POST", f"{self.path}/unRegisterReplica", data=form))
        if store is not None:
            store.delete_replica(replica_id)

    def download_replica_page(
        self,
        request: ReplicaPageRequest,
        grpc_channel: Any,
        options: ReplicaGrpcOptions | None = None,
    ) -> ReplicaPageResponse:
        """Fetch one resumable gRPC ``DownloadReplicaPage`` snapshot or delta page."""
        validated = validate_replica_page_request(request)
        rpc = make_unary_replica_callable(grpc_channel)
        response: ReplicaPageResponse = rpc(validated, **grpc_call_kwargs(options))
        return response

    def sync_grpc_replica(
        self,
        store: LocalReplicaStore,
        grpc_channel: Any,
        options: ReplicaGrpcSyncOptions,
    ) -> LocalReplicaState:
        """Resume and drain gRPC replica pages into ``store`` until a checkpoint completes.

        When the server cannot continue from the stored position, it asks for a new
        replica. The whole layer is then downloaded again and replaces the stored features
        once all of it has arrived. Queued edits stay.
        """
        service_id = _service_label(self.service_id)
        replica_id, stored = _init_grpc_state((str(client_base_url(self.client)), service_id), store, options)
        for start in resumable_states(stored):
            state = store.save_replica(start)
            try:
                for page in self._replica_pages(state, grpc_channel, options):
                    state = store.apply_replica_page(replica_id, options.layer_id, page)
                return state
            except Exception as error:
                if not lost_position(error, start):
                    raise
        beginning = replace(stored, checkpoint=None, page_token=None)
        pages = [page for page in self._replica_pages(beginning, grpc_channel, options)]
        return store.replace_with_replica_pages(replica_id, options.layer_id, pages)

    def _replica_pages(
        self, start: LocalReplicaState, grpc_channel: Any, options: ReplicaGrpcSyncOptions
    ) -> Iterator[ReplicaPageResponse]:
        state = start

        def fetch(_: PagePosition) -> PageReading[ReplicaPageResponse]:
            nonlocal state
            request = next_grpc_page_request(state.service_id, state, options)
            page = self.download_replica_page(request, grpc_channel, options.grpc_options)
            state = replace(state, page_token=page.next_page_token)
            return replica_page_reading(page)

        yield from walk_pages(fetch, PageWindow(options.page_size, start_key=start.page_token))
# gen_sync: end ReplicaSyncClient


class AsyncReplicaSyncClient(_AsyncProtocol):
    """Asynchronous client for Honua FeatureServer offline replica lifecycle and sync."""

    def __init__(self, client: SupportsAsyncRequest, service_id: str | ServiceAddress) -> None:
        super().__init__(client)
        self.service_id = service_id
        self.path = resolve_replica_service_path(service_id, base_url=str(client_base_url(client)))

    async def list_replicas(self) -> tuple[ReplicaSummary, ...]:
        """List replicas registered on the service."""
        payload = await self._json("GET", f"{self.path}/replicas", params={"f": "json", "returnLastSyncDate": "true"})
        return parse_replica_summaries(payload)

    async def get_replica(self, replica_id: str) -> ReplicaInfo:
        """Fetch metadata and generation cursors for a registered replica."""
        segment = encode_replica_id_segment(replica_id)
        return parse_replica_info(await self._json("GET", f"{self.path}/replicas/{segment}", params={"f": "json"}))

    async def create_replica(
        self,
        options: CreateReplicaOptions,
        store: LocalReplicaStore | None = None,
    ) -> CreateReplicaResult:
        """Create and register a replica; optionally persist its initial snapshot to ``store``."""
        form = build_create_replica_form(options)
        object_id_fields = await self._object_id_fields(requested_layer_ids(options)) if store is not None else {}
        reply = parse_create_replica(await self._json("POST", f"{self.path}/createReplica", data=form))
        result = replace(reply, replica_sr=options.replica_sr)
        if store is not None:
            unread = [layer.layer_id for layer in result.layers if layer.layer_id not in object_id_fields]
            object_id_fields.update(await self._object_id_fields(unread))
            store.apply_create_replica(_service_label(self.service_id), result, object_id_fields)
        return result

    async def _object_id_fields(self, layer_ids: Iterable[int]) -> dict[int, str]:
        return {
            layer_id: parse_object_id_field(
                layer_id, await self._json("GET", f"{self.path}/{layer_id}", params={"f": "json"})
            )
            for layer_id in layer_ids
        }

    async def _store_object_id_fields(
        self, replica_id: str, layer_ids: Iterable[int], store: LocalReplicaStore
    ) -> None:
        unknown = [layer_id for layer_id in layer_ids if store.object_id_field(replica_id, layer_id) is None]
        store.set_object_id_fields(replica_id, await self._object_id_fields(unknown))

    async def extract_changes(self, options: ExtractChangesOptions) -> ExtractChangesResult:
        """Extract delta changes for a replica or explicit layer generation cursors."""
        form = build_extract_changes_form(options)
        return parse_extract_changes(await self._json("POST", f"{self.path}/extractChanges", data=form))

    async def synchronize(
        self,
        options: SynchronizeReplicaOptions,
        store: LocalReplicaStore | None = None,
    ) -> SynchronizeReplicaResult:
        """Execute download, upload, or bidirectional replica sync.

        The download position in ``store`` moves only when the reply is complete. When the
        reply exceeds the transfer limit, use :meth:`pull_changes` to download the rest.
        Without a ``replica_server_gen`` the download starts at the stored position, and one
        that starts later raises, because the store would miss the changes in between.
        """
        if store is not None:
            options = continuing_download(options, store.get_replica(options.replica_id))
        form = build_synchronize_form(options)
        if store is not None and options.sync_direction != "upload":
            store.begin_download(options.replica_id)
        payload = await self._json(
            "POST",
            f"{self.path}/synchronizeReplica",
            data=form,
            idempotency_key=options.idempotency_key,
        )
        result = parse_synchronize_replica(payload)
        result = replace(result, conflicts=with_sent_edits(result.conflicts, options.edits))
        if store is not None and store.get_replica(options.replica_id) is not None:
            await self._apply_download(options.replica_id, result, store)
        return result if result.replica_id is not None else replace(result, replica_id=options.replica_id)

    async def _apply_download(
        self, replica_id: str, result: SynchronizeReplicaResult, store: LocalReplicaStore
    ) -> None:
        await self._store_object_id_fields(
            replica_id, dict.fromkeys(change.layer_id for change in result.edits), store
        )
        store.apply_sync_result(replace(result, replica_id=replica_id))

    async def pull_changes(self, replica_id: str, store: LocalReplicaStore | None = None) -> SynchronizeReplicaResult:
        """Download server changes for a replica, resuming from ``store`` cursors when provided.

        With a known replica in ``store``, this repeats the download until the server has no
        more changes. The stored position moves only then, so a pull that fails part way
        loses nothing and the next one starts from the same position.

        When the changes since that position are gone from the server, it sends a complete
        copy. This replaces the stored features once all of it has arrived, and the result
        states ``full_resync_required``. Queued edits stay.

        A change to a feature with a queued edit opens a conflict in ``store`` that holds both
        sides: see ``store.list_conflicts()``. After a pull that did not finish, a push with
        ``conflict_handling="manualReview"`` raises until another one does.
        """
        state = store.get_replica(replica_id) if store is not None else None
        if store is None or state is None:
            return await self.synchronize(SynchronizeReplicaOptions(replica_id=replica_id), store=store)
        store.begin_download(replica_id)
        windows = PullWindows(state)
        while windows.incomplete:
            window = await self.synchronize(
                SynchronizeReplicaOptions(replica_id=replica_id, replica_server_gen=windows.position)
            )
            windows.add(window)
            if not windows.is_full_copy:
                await self._apply_download(replica_id, window, store)
        result = windows.merged()
        if windows.is_full_copy:
            await self._apply_download(replica_id, result, store)
        return result

    async def push_edits(
        self,
        replica_id: str,
        edits: Sequence[ReplicaLayerEdits] | None = None,
        store: LocalReplicaStore | None = None,
        **options: Unpack[PushEditsOptions],
    ) -> SynchronizeReplicaResult:
        """Upload local edits for a replica.

        Without ``edits``, the queue in ``store`` is uploaded. Each request keeps one
        idempotency key in ``store`` and is sent again by the next push until its outcome
        is known, so a lost reply neither drops nor repeats an edit. An edit that the server
        did not apply stays in the queue with a ``rejection`` and the edits after it are still sent.
        After 23 hours the server may have forgotten the key, so the edits stay in the queue
        with an ``outcome_unknown``. Until you resolve, requeue or discard all of these edits,
        every push lists them in ``rejected_edits`` and is not a ``success``.

        A long queue goes out in several requests that fit the server's edit limit, with the
        edits of one feature in order. With ``conflict_handling="manualReview"`` the server
        does not apply an edit to a feature that it changed since the last download, and an edit
        is not sent when a download delivered such a change after it was queued. The edit
        and the conflict stay in ``store`` until ``store.resolve_conflict()``. Explicit
        ``edits`` are one request as you built it, and the result is a ``success`` only when
        the server applied them all. To repeat them yourself, call
        :meth:`synchronize` with an ``idempotency_key`` in its options.
        """
        conflict_handling = _conflict_handling(options)
        if edits is not None:
            request = replace(
                _explicit_push_options(replica_id, edits, store), conflict_handling=conflict_handling
            )
            return with_success_only_if_all_applied(edits, await self.synchronize(request, store=store))
        if store is None:
            raise HonuaReplicaSyncError("Provide edits or a LocalReplicaStore with queued pending edits.")
        push = QueuePush(replica_id, store, conflict_handling)
        await self._store_object_id_fields(replica_id, push.layer_ids, store)
        while upload := push.next_upload():
            try:
                push.add(await self._send_upload(upload, store))
            except HonuaHttpError as error:
                if not push.continue_after(upload, error):
                    raise
        return push.merged()

    async def _send_upload(self, upload: QueuedUpload, store: LocalReplicaStore) -> SynchronizeReplicaResult:
        try:
            payload = await self._json(
                "POST", f"{self.path}/synchronizeReplica", data=upload.form, idempotency_key=upload.upload_key
            )
        except HonuaHttpError as error:
            record_refusal(upload, error, store)
            raise
        result = parse_synchronize_replica(payload)
        if result.success:
            store.settle_upload(upload, result)
        else:
            store.release_upload(upload)
        return result

    async def unregister_replica(self, replica_id: str, store: LocalReplicaStore | None = None) -> None:
        """Unregister a replica on the server, then delete it from ``store`` if one is given.

        Raises :class:`~honua_sdk.errors.HonuaResponseError` and leaves ``store`` as it
        was when the server does not confirm the removal.
        """
        form = {"f": "json", "replicaID": require_replica_id(replica_id)}
        require_unregistered(await self._json("POST", f"{self.path}/unRegisterReplica", data=form))
        if store is not None:
            store.delete_replica(replica_id)

    async def download_replica_page(
        self,
        request: ReplicaPageRequest,
        grpc_channel: Any,
        options: ReplicaGrpcOptions | None = None,
    ) -> ReplicaPageResponse:
        """Fetch one resumable gRPC ``DownloadReplicaPage`` snapshot or delta page."""
        validated = validate_replica_page_request(request)
        rpc = make_unary_replica_callable(grpc_channel)
        response: ReplicaPageResponse = await rpc(validated, **grpc_call_kwargs(options))
        return response

    async def sync_grpc_replica(
        self,
        store: LocalReplicaStore,
        grpc_channel: Any,
        options: ReplicaGrpcSyncOptions,
    ) -> LocalReplicaState:
        """Resume and drain gRPC replica pages into ``store`` until a checkpoint completes.

        When the server cannot continue from the stored position, it asks for a new
        replica. The whole layer is then downloaded again and replaces the stored features
        once all of it has arrived. Queued edits stay.
        """
        service_id = _service_label(self.service_id)
        replica_id, stored = _init_grpc_state((str(client_base_url(self.client)), service_id), store, options)
        for start in resumable_states(stored):
            state = store.save_replica(start)
            try:
                async for page in self._replica_pages(state, grpc_channel, options):
                    state = store.apply_replica_page(replica_id, options.layer_id, page)
                return state
            except Exception as error:
                if not lost_position(error, start):
                    raise
        beginning = replace(stored, checkpoint=None, page_token=None)
        pages = [page async for page in self._replica_pages(beginning, grpc_channel, options)]
        return store.replace_with_replica_pages(replica_id, options.layer_id, pages)

    async def _replica_pages(
        self, start: LocalReplicaState, grpc_channel: Any, options: ReplicaGrpcSyncOptions
    ) -> AsyncIterator[ReplicaPageResponse]:
        state = start

        async def fetch(_: PagePosition) -> PageReading[ReplicaPageResponse]:
            nonlocal state
            request = next_grpc_page_request(state.service_id, state, options)
            page = await self.download_replica_page(request, grpc_channel, options.grpc_options)
            state = replace(state, page_token=page.next_page_token)
            return replica_page_reading(page)

        async for page in walk_pages_async(fetch, PageWindow(options.page_size, start_key=start.page_token)):
            yield page
