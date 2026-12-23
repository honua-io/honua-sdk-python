"""How a pull walks the download windows of a replica."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import replace

from ._replica_sync_models import HonuaReplicaSyncError, LocalReplicaState, SynchronizeReplicaResult


def _position(server_gen: int | None, layer_server_gens: Iterable[int]) -> int | None:
    """Return the generation that every layer has reached. A per-layer replica reports no common one."""
    return server_gen if server_gen is not None else min(layer_server_gens, default=None)


def stored_position(state: LocalReplicaState) -> int | None:
    """Return the generation up to which the local copy is complete."""
    return _position(state.server_gen, state.layer_server_gens.values())


def needs_another_window(window: SynchronizeReplicaResult) -> bool:
    """Whether the server holds more changes than *window* delivered."""
    return window.success and window.exceeded_transfer_limit


def next_position(position: int | None, window: SynchronizeReplicaResult) -> int:
    """Return where the window after *window* starts."""
    reached = _position(window.server_gen, (item.server_gen for item in window.layer_server_gens))
    if reached is None or (position is not None and reached <= position):
        raise HonuaReplicaSyncError(f"The server has more changes but its reply did not advance past {position}.")
    return reached


def merge_pull_results(windows: Sequence[SynchronizeReplicaResult]) -> SynchronizeReplicaResult:
    """Combine the windows of one pull. The last window states the outcome and the position reached."""
    return replace(
        windows[-1],
        edits=tuple(change for window in windows for change in window.edits),
        conflicts=tuple(conflict for window in windows for conflict in window.conflicts),
    )
