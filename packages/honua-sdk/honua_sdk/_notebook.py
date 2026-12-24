"""Jupyter / IPython HTML cards (``_repr_html_``) and interactive ``.explore()`` helpers."""

from __future__ import annotations

import html
from collections.abc import Mapping, Sequence
from typing import Any

from ._redaction import redact_url
from ._result_crs import _crs_for_typed

_MAX_PREVIEW_ROWS = 5
_MAX_PREVIEW_COLS = 8
_MAX_CELL_CHARS = 48
_VIZ_INSTALL_MESSAGE = (
    "Interactive map previews require optional visualization dependencies (lonboard or geopandas+folium). "
    "Install them with:  pip install 'honua-sdk[viz]'"
)

_CARD_STYLE = (
    "font-family:ui-sans-serif,system-ui,-apple-system,sans-serif;"
    "border:1px solid #d0d7de;border-radius:8px;padding:12px 14px;"
    "max-width:780px;line-height:1.45;font-size:13px;"
)
_BADGE_STYLE = (
    "display:inline-block;padding:1px 7px;border-radius:12px;"
    "background:#eef2ff;color:#1e3a8a;font-size:11px;font-weight:600;margin-left:6px;"
)
_TABLE_STYLE = "border-collapse:collapse;width:100%;margin-top:8px;font-size:12px;"
_TH_STYLE = "text-align:left;border-bottom:1px solid #d0d7de;padding:4px 8px;background:#f6f8fa;"
_TD_STYLE = "border-bottom:1px solid #eaeef2;padding:4px 8px;vertical-align:top;"


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _truncate(value: Any) -> str:
    text = str(value)
    if len(text) > _MAX_CELL_CHARS:
        return f"{text[: _MAX_CELL_CHARS - 1]}..."
    return text


def _kv_rows(items: Sequence[tuple[str, str]]) -> str:
    cells = "".join(
        f'<tr><th style="{_TH_STYLE}width:140px;">{_esc(label)}</th>'
        f'<td style="{_TD_STYLE}">{_esc(val)}</td></tr>'
        for label, val in items
    )
    return f'<table style="{_TABLE_STYLE}"><tbody>{cells}</tbody></table>'


def render_source_html(source: Any) -> str:
    """Render an XSS-escaped HTML summary card for a :class:`Source` or :class:`AsyncSource`."""
    descriptor = source.descriptor
    locator = descriptor.locator
    mode = "async" if type(source).__name__.startswith("Async") else "sync"
    rows: list[tuple[str, str]] = [("Protocol", descriptor.protocol)]
    if locator.service_id is not None:
        rows.append(("Service", locator.service_id))
    if locator.layer_id is not None:
        rows.append(("Layer", str(locator.layer_id)))
    if locator.collection_id is not None:
        rows.append(("Collection", locator.collection_id))
    if locator.entity_set is not None:
        rows.append(("Entity Set", locator.entity_set))
    if locator.url is not None:
        rows.append(("URL", redact_url(locator.url)))
    caps = ", ".join(sorted(descriptor.capabilities))
    if caps:
        rows.append(("Capabilities", caps))
    header = (
        f"<div><strong>{_esc(type(source).__name__)}</strong> "
        f"<code>{_esc(descriptor.id)}</code>"
        f'<span style="{_BADGE_STYLE}">{_esc(mode)}</span></div>'
    )
    return f'<div style="{_CARD_STYLE}">{header}{_kv_rows(rows)}</div>'


def _preview_columns(features: Sequence[Any]) -> list[str]:
    columns: list[str] = []
    seen: set[str] = set()
    for feat in features[:_MAX_PREVIEW_ROWS]:
        props = getattr(feat, "properties", None)
        if not isinstance(props, Mapping):
            continue
        for key in props:
            name = str(key)
            if name not in seen:
                seen.add(name)
                columns.append(name)
                if len(columns) >= _MAX_PREVIEW_COLS:
                    return columns
    return columns


def _render_feature_preview_table(features: Sequence[Any]) -> str:
    if not features:
        return '<div style="margin-top:6px;color:#57606a;">No features returned.</div>'
    columns = _preview_columns(features)
    has_geom = any(getattr(feat, "geometry", None) is not None for feat in features[:_MAX_PREVIEW_ROWS])
    headers = ["id", *columns, *(["geometry"] if has_geom else [])]
    thead = "".join(f'<th style="{_TH_STYLE}">{_esc(col)}</th>' for col in headers)
    body_rows: list[str] = []
    for feat in features[:_MAX_PREVIEW_ROWS]:
        props = getattr(feat, "properties", {}) or {}
        vals = [_truncate(getattr(feat, "id", ""))]
        vals.extend(_truncate(props.get(col, "")) for col in columns)
        if has_geom:
            geom = getattr(feat, "geometry", None)
            geom_label = geom.get("type", "geometry") if isinstance(geom, Mapping) else ""
            vals.append(_truncate(geom_label))
        cells = "".join(f'<td style="{_TD_STYLE}">{_esc(val)}</td>' for val in vals)
        body_rows.append(f"<tr>{cells}</tr>")
    more = ""
    if len(features) > _MAX_PREVIEW_ROWS:
        remaining = len(features) - _MAX_PREVIEW_ROWS
        more = f'<div style="margin-top:4px;color:#57606a;">... and {remaining} more feature(s)</div>'
    tbody = "".join(body_rows)
    return f'<table style="{_TABLE_STYLE}"><thead><tr>{thead}</tr></thead><tbody>{tbody}</tbody></table>{more}'


def render_result_html(result: Any) -> str:
    """Render an XSS-escaped HTML summary + preview table for a :class:`Result`."""
    count = len(result.features)
    badges = [f'<span style="{_BADGE_STYLE}">{count} feature(s)</span>']
    if result.protocol:
        badges.append(f'<span style="{_BADGE_STYLE}">{_esc(result.protocol)}</span>')
    if result.total_count is not None:
        badges.append(f'<span style="{_BADGE_STYLE}">total: {_esc(result.total_count)}</span>')
    if result.exceeded_transfer_limit:
        badges.append(f'<span style="{_BADGE_STYLE}">truncated</span>')
    title = f" <code>{_esc(result.source_id)}</code>" if result.source_id else ""
    header = f"<div><strong>Result</strong>{title}{''.join(badges)}</div>"
    return f'<div style="{_CARD_STYLE}">{header}{_render_feature_preview_table(result.features)}</div>'


def render_layer_schema_html(schema: Any) -> str:
    """Render an XSS-escaped HTML card + field table for a :class:`LayerSchema`."""
    badges: list[str] = []
    if schema.layer_id is not None:
        badges.append(f'<span style="{_BADGE_STYLE}">layer {_esc(schema.layer_id)}</span>')
    if schema.geometry_type:
        badges.append(f'<span style="{_BADGE_STYLE}">{_esc(schema.geometry_type)}</span>')
    if schema.srid is not None:
        badges.append(f'<span style="{_BADGE_STYLE}">{_esc(_crs_for_typed(schema.srid))}</span>')
    header = f"<div><strong>LayerSchema</strong> <code>{_esc(schema.name)}</code>{''.join(badges)}</div>"
    meta_rows: list[tuple[str, str]] = []
    if schema.object_id_field:
        meta_rows.append(("Object ID Field", schema.object_id_field))
    if schema.extent is not None:
        meta_rows.append(("Extent", str(schema.extent.bbox)))
    meta_html = _kv_rows(meta_rows) if meta_rows else ""
    field_rows = "".join(
        f'<tr><td style="{_TD_STYLE}"><code>{_esc(fld.name)}</code></td>'
        f'<td style="{_TD_STYLE}">{_esc(fld.type)}</td>'
        f'<td style="{_TD_STYLE}">{_esc(fld.alias or "")}</td>'
        f'<td style="{_TD_STYLE}">{"yes" if fld.nullable else "no"}</td></tr>'
        for fld in schema.fields
    )
    fields_html = (
        f'<table style="{_TABLE_STYLE}"><thead><tr>'
        f'<th style="{_TH_STYLE}">Field</th><th style="{_TH_STYLE}">Type</th>'
        f'<th style="{_TH_STYLE}">Alias</th><th style="{_TH_STYLE}">Nullable</th>'
        f"</tr></thead><tbody>{field_rows}</tbody></table>"
        if field_rows
        else '<div style="margin-top:6px;color:#57606a;">No fields declared.</div>'
    )
    return f'<div style="{_CARD_STYLE}">{header}{meta_html}{fields_html}</div>'


def _explore_with_lonboard(gdf: Any, viz_kwargs: Mapping[str, Any]) -> Any:
    try:
        import lonboard  # noqa: PLC0415
    except ImportError as exc:
        raise ImportError(_VIZ_INSTALL_MESSAGE) from exc
    # The tooltip puts a value into the page as markup. The side panel shows it as text by itself.
    has_tooltip = (viz_kwargs.get("map_kwargs") or {}).get("show_tooltip")
    return lonboard.viz(_with_attributes_as_text(gdf) if has_tooltip else gdf, **viz_kwargs)


#: The preview options that repeat names or values of the data.
_OPTIONS_THAT_NAME_DATA = ("column", "tooltip", "popup", "categories")


def _as_text(value: Any) -> Any:
    """Return *value* with every string in it escaped, so that a web page shows it as it is."""
    if isinstance(value, str):
        return html.escape(value)
    if isinstance(value, Mapping):
        return {_as_text(name): _as_text(member) for name, member in value.items()}
    if isinstance(value, list | tuple):
        return [_as_text(member) for member in value]
    if getattr(getattr(value, "dtype", None), "kind", "") in ("O", "U"):
        return _texts_as_text(value)
    return value


def _texts_as_text(values: Any) -> Any:
    """Return an array or series of strings with each one escaped, and with the same index."""
    import pandas  # noqa: PLC0415

    escaped = pandas.Series(values).map(_as_text)
    return escaped if isinstance(values, pandas.Series) else escaped.to_numpy()


def _with_attributes_as_text(gdf: Any) -> Any:
    """Return a copy of *gdf* for a renderer that would otherwise put its attributes into a page as markup."""
    attributes = [name for name, dtype in gdf.dtypes.items() if dtype.name != "geometry"]
    shown = gdf.copy(deep=False)
    for name in attributes:
        if gdf.dtypes[name].kind not in "biufcmM":
            shown[name] = _as_text(gdf[name])
    shown.index = _index_as_text(gdf.index)
    return shown.rename(columns={name: _as_text(name) for name in attributes})


def _index_as_text(index: Any) -> Any:
    if index.nlevels > 1:
        shown = index.set_levels([level.map(_as_text) for level in index.levels])
    else:
        shown = index.map(_as_text)
    return shown.set_names([_as_text(name) for name in index.names])


def _explore_with_geopandas(gdf: Any, viz_kwargs: Mapping[str, Any]) -> Any:
    options = {
        name: _as_text(value) if name in _OPTIONS_THAT_NAME_DATA else value for name, value in viz_kwargs.items()
    }
    try:
        return _with_attributes_as_text(gdf).explore(**options)
    except ImportError as exc:
        raise ImportError(_VIZ_INSTALL_MESSAGE) from exc


def explore_geodataframe(
    gdf: Any,
    *,
    renderer: str = "auto",
    viz_kwargs: Mapping[str, Any] | None = None,
) -> Any:
    """Render an interactive map preview using ``lonboard.viz`` or ``GeoDataFrame.explore()``."""
    kwargs = dict(viz_kwargs or {})
    mode = renderer.strip().lower()
    if mode == "lonboard":
        return _explore_with_lonboard(gdf, kwargs)
    if mode == "geopandas":
        return _explore_with_geopandas(gdf, kwargs)
    if mode == "auto":
        try:
            import lonboard  # noqa: F401, PLC0415
        except ImportError:
            return _explore_with_geopandas(gdf, kwargs)
        return _explore_with_lonboard(gdf, kwargs)
    raise ValueError(f"Unsupported explore renderer {renderer!r}. Expected one of: 'auto', 'lonboard', 'geopandas'.")


def explore_result(result: Any, *, renderer: str = "auto", **kwargs: Any) -> Any:
    """Convert a :class:`Result` to a GeoDataFrame and return an interactive map widget."""
    try:
        gdf = result.to_geodataframe()
    except ImportError as exc:
        raise ImportError(_VIZ_INSTALL_MESSAGE) from exc
    return explore_geodataframe(gdf, renderer=renderer, viz_kwargs=kwargs)
