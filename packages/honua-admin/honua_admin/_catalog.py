"""One page of the admin service list or the published-layer list."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ._models import AdminServiceSummary, PublishedLayerSummary, _snake_keys


def _page_int(value: Any, default: int) -> int:
    return default if value is None else int(value)


def _count(value: Any) -> int | None:
    return None if value is None else int(value)


def _require_page(data: Any, kind: str) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError(f"{kind} data must be a page object.")
    return _snake_keys(data)


def _page_items(raw: Any, parse: Any, kind: str) -> list[Any]:
    if not isinstance(raw, list) or any(not isinstance(item, dict) for item in raw):
        raise ValueError(f"{kind} items must be a list of objects.")
    return [parse(item) for item in raw]


def _page_counts(parsed: dict[str, Any]) -> tuple[int, int, int | None]:
    return (
        _page_int(parsed.get("page"), 1),
        _page_int(parsed.get("page_size"), 100),
        _count(parsed.get("total")),
    )


@dataclass(frozen=True, slots=True)
class ServiceListQuery:
    """Selects one page of the admin service list."""

    page: int = 1
    page_size: int = 100
    name_query: str | None = None
    folder_id: str | None = None


@dataclass(frozen=True, slots=True)
class ServiceListPage:
    """One page of admin services and the count of every match, if the server gave one."""

    items: list[AdminServiceSummary]
    page: int
    page_size: int
    total: int | None
    layer_total: int | None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ServiceListPage:
        parsed = _require_page(data, "Service list")
        page, page_size, total = _page_counts(parsed)
        return cls(
            items=_page_items(parsed.get("items"), AdminServiceSummary.from_dict, "Service list"),
            page=page,
            page_size=page_size,
            total=total,
            layer_total=_count(parsed.get("layer_total")),
        )


@dataclass(frozen=True, slots=True)
class LayerListQuery:
    """Selects one page of layers published on a connection."""

    page: int = 1
    page_size: int = 100
    name_query: str | None = None
    service_name: str | None = None


@dataclass(frozen=True, slots=True)
class PublishedLayerPage:
    """One page of published layers and the count of every match, if the server gave one."""

    items: list[PublishedLayerSummary]
    page: int
    page_size: int
    total: int | None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PublishedLayerPage:
        parsed = _require_page(data, "Layer list")
        page, page_size, total = _page_counts(parsed)
        return cls(
            items=_page_items(parsed.get("items"), PublishedLayerSummary.from_dict, "Layer list"),
            page=page,
            page_size=page_size,
            total=total,
        )
