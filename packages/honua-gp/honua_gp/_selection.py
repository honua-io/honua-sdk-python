"""The selected features of a layer, kept apart from its filter."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ._layer_reads import LayerReader, open_layer
from ._output_artifact import OutputArtifactSource
from ._session import HonuaSession, LayerAlias

SELECTION_TYPES = frozenset({
    "NEW_SELECTION",
    "ADD_TO_SELECTION",
    "REMOVE_FROM_SELECTION",
    "SUBSET_SELECTION",
    "CLEAR_SELECTION",
    "SWITCH_SELECTION",
})


@dataclass(frozen=True)
class Selection:
    """Return value for ``SelectLayerByAttribute`` and ``SelectLayerByLocation``."""

    layer_name: str
    count: int
    object_ids: tuple[int, ...] | None
    """Object ids of the selected features; ``None`` when the layer has no selection."""
    selection_type: str

    def __int__(self) -> int:
        return self.count

    def __str__(self) -> str:
        return self.layer_name

    def __getitem__(self, index: int) -> Any:
        # The scripting API returns (layer, count) -- preserve that idiom.
        return (self.layer_name, self.count)[index]


def _combined(existing: frozenset[int] | None, selection_type: str, matched: frozenset[int]) -> frozenset[int]:
    if selection_type == "ADD_TO_SELECTION":
        return (existing or frozenset()) | matched
    if selection_type == "REMOVE_FROM_SELECTION":
        return (existing or frozenset()) - matched
    if selection_type == "SUBSET_SELECTION" and existing is not None:
        return existing & matched
    return matched


def change_selection(
    alias: LayerAlias,
    selection_type: str,
    find_matches: Callable[[LayerReader], frozenset[int]],
    *,
    session: HonuaSession,
) -> Selection:
    """Apply one selection change; a failed read leaves the selection as it was."""

    layer = open_layer(alias.name, session=session).whole_layer()
    selection = None
    if selection_type == "CLEAR_SELECTION":
        count = layer.count()
    else:
        if isinstance(layer.source, OutputArtifactSource):
            raise layer.source.refusal(
                "Selecting features", "honua_gp does not evaluate selections against inline GP job results"
            )
        selection = _combined(alias.selection, selection_type, find_matches(layer))
        count = len(selection)
    alias.selection = selection
    return Selection(
        layer_name=alias.name,
        count=count,
        object_ids=None if selection is None else tuple(sorted(selection)),
        selection_type=selection_type,
    )


__all__ = ["SELECTION_TYPES", "Selection", "change_selection"]
