"""How a pull walks the download windows of a replica."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace

from ._replica_sync_models import HonuaReplicaSyncError, LocalReplicaState, SynchronizeReplicaResult


def download_position(state: LocalReplicaState) -> int | None:
    """Return the generation that the stored copy has reached in every layer."""
    return _position(state.server_gen, state.layer_server_gens.values())


def _position(server_gen: int | None, layer_server_gens: Iterable[int]) -> int | None:
    """Return the generation that every layer has reached. A per-layer replica reports no common one."""
    return server_gen if server_gen is not None else min(layer_server_gens, default=None)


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
