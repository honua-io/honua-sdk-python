"""How a pull walks the download windows of a replica."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from dataclasses import replace

from ._replica_sync_models import (
    HonuaReplicaSyncError,
    LocalReplicaState,
    PendingLocalEdit,
    SynchronizeReplicaOptions,
    SynchronizeReplicaResult,
)


def download_position(state: LocalReplicaState) -> int | None:
    """Return the generation that the stored copy has reached in every layer."""
    return _position(state.server_gen, state.layer_server_gens.values())


def continuing_download(
    options: SynchronizeReplicaOptions, state: LocalReplicaState | None
) -> SynchronizeReplicaOptions:
    """Return *options* for a download that joins the stored copy without a gap.

    Raises :class:`HonuaReplicaSyncError` when they ask for a later start than the stored position.
    """
    stored = download_position(state) if state is not None else None
    if stored is None or options.sync_direction == "upload":
        return options
    if options.replica_server_gen is not None and options.replica_server_gen > stored:
        raise HonuaReplicaSyncError(
            f"A download from {options.replica_server_gen} skips changes, because the store holds those up to {stored}."
        )
    return options if options.replica_server_gen is not None else replace(options, replica_server_gen=stored)


def _position(server_gen: int | None, layer_server_gens: Iterable[int]) -> int | None:
    """Return the generation that every layer has reached. A per-layer replica reports no common one."""
    return server_gen if server_gen is not None else min(layer_server_gens, default=None)


def is_complete_copy(result: SynchronizeReplicaResult) -> bool:
    """Whether *result* replaces every stored feature of the replica."""
    return result.full_resync_required and moves_position(result)


def moves_position(result: SynchronizeReplicaResult) -> bool:
    """Whether the server has delivered every change up to the position that *result* states."""
    return result.sync_direction != "upload" and not result.exceeded_transfer_limit


def state_after(existing: LocalReplicaState, result: SynchronizeReplicaResult) -> LocalReplicaState:
    """Return the state that holds the position *result* reached. A complete copy replaces every position."""
    if not moves_position(result):
        return existing
    stated = {item.layer_id: item.server_gen for item in result.layer_server_gens}
    if is_complete_copy(result) and (stated or result.server_gen is not None):
        return replace(existing, server_gen=result.server_gen, layer_server_gens=stated, is_partial=False)
    return replace(
        existing,
        server_gen=existing.server_gen if result.server_gen is None else result.server_gen,
        layer_server_gens={**existing.layer_server_gens, **stated},
        is_partial=False,
    )


class PullWindows:
    """The windows of one pull, and the position that the next one starts from.

    A window that states ``full_resync_required`` starts a complete copy of the replica,
    so it takes the place of the windows before it.
    """

    def __init__(self, state: LocalReplicaState) -> None:
        self.position = download_position(state)
        self._windows: list[SynchronizeReplicaResult] = []
        self._full_copy_reached: int | None = None

    @property
    def incomplete(self) -> bool:
        """Whether the server holds more changes than the windows delivered."""
        return not self._windows or (self._windows[-1].success and self._windows[-1].exceeded_transfer_limit)

    @property
    def is_full_copy(self) -> bool:
        """Whether the windows replace the local copy rather than change it."""
        return bool(self._windows) and self._windows[0].full_resync_required

    def add(self, window: SynchronizeReplicaResult) -> None:
        """Take the reply to the request that started at :attr:`position`."""
        passed = self.position
        if window.full_resync_required:
            self._windows.clear()
            passed = self._full_copy_reached
        self._windows.append(window)
        if not self.incomplete:
            return
        reached = _position(window.server_gen, (item.server_gen for item in window.layer_server_gens))
        if reached is None or (passed is not None and reached <= passed):
            raise HonuaReplicaSyncError(f"The server has more changes but its reply did not advance past {passed}.")
        self.position = reached
        if window.full_resync_required:
            self._full_copy_reached = reached

    def merged(self) -> SynchronizeReplicaResult:
        """Combine the windows. The last one states the outcome, and the last mention of a layer its position."""
        layer_gens = {item.layer_id: item for window in self._windows for item in window.layer_server_gens}
        return replace(
            self._windows[-1],
            edits=tuple(change for window in self._windows for change in window.edits),
            conflicts=tuple(conflict for window in self._windows for conflict in window.conflicts),
            layer_server_gens=tuple(layer_gens.values()),
            full_resync_required=self.is_full_copy,
        )


class DownloadMarks:
    """Which replicas of a store have a download that was requested and has not been stored completely.

    Every method runs inside the transaction of its caller.
    """

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._conn = connection

    def begin(self, replica_id: str) -> None:
        """Mark the download of *replica_id* as unfinished."""
        self._conn.execute("UPDATE replicas SET download_unfinished = 1 WHERE replica_id = ?", (replica_id,))

    def finish(self, replica_id: str) -> None:
        """Record that the store holds every change that the server had."""
        self._conn.execute("UPDATE replicas SET download_unfinished = 0 WHERE replica_id = ?", (replica_id,))

    def is_unfinished(self, replica_id: str) -> bool:
        """Whether the server may have sent changes that the store does not hold."""
        row = self._conn.execute(
            "SELECT download_unfinished FROM replicas WHERE replica_id = ?", (replica_id,)
        ).fetchone()
        return row is not None and bool(row["download_unfinished"])

    def require_finished(self, replica_id: str, edits: Iterable[PendingLocalEdit]) -> None:
        """Raise when *edits* change features and the server may have sent changes that they were not compared with."""
        if self.is_unfinished(replica_id) and any(edit.operation != "add" for edit in edits):
            raise HonuaReplicaSyncError(
                "The last download of this replica did not finish, so a change of another user could be"
                " overwritten unseen. Call pull_changes() before you push with 'manualReview'."
            )
