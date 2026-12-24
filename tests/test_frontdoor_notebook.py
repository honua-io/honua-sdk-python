"""Tests for notebook DX: XSS-escaped _repr_html_() cards and interactive .explore()."""

from __future__ import annotations

import builtins
import sys
import types
from typing import Any, ClassVar

import httpx
import pytest

from honua_sdk import (
    AsyncHonuaClient,
    Extent,
    Field,
    HonuaClient,
    LayerSchema,
    QueryFeature,
    Result,
    SourceDescriptor,
    SourceLocator,
)


def test_source_and_schema_repr_html_escape_xss() -> None:
    xss = '<script>alert("xss")</script>'
    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(lambda r: httpx.Response(200))) as client:
        src = client.source(
            SourceDescriptor(
                id=xss,
                protocol="geoservices-feature-service",
                locator=SourceLocator(service_id=xss, layer_id=2),
            )
        )
        src_html = src._repr_html_()
        assert "<script>" not in src_html
        assert "&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;" in src_html
        assert "geoservices-feature-service" in src_html

    schema = LayerSchema(
        name=xss,
        layer_id=2,
        geometry_type="Polygon",
        srid=4326,
        object_id_field="OBJECTID",
        extent=Extent(xmin=-157.0, ymin=20.0, xmax=-156.0, ymax=21.0, srid=4326),
        fields=(Field(name=xss, type="esriFieldTypeString", alias=xss, nullable=False),),
    )
    schema_html = schema._repr_html_()
    assert "<script>" not in schema_html
    assert "&lt;script&gt;" in schema_html
    assert "EPSG:4326" in schema_html


def test_result_repr_html_escapes_xss_and_renders_truncation() -> None:
    xss = '<script>alert("xss")</script>'
    res = Result(
        features=tuple(
            QueryFeature(
                id=i,
                properties={xss: f"val-{i}-{xss}"},
                geometry={"type": "Point", "coordinates": [0, 0]},
            )
            for i in range(7)
        ),
        protocol="geoservices-feature-service",
        source_id=xss,
        total_count=7,
        exceeded_transfer_limit=True,
    )
    res_html = res._repr_html_()
    assert "<script>" not in res_html
    assert "&lt;script&gt;" in res_html
    assert "more feature(s)" in res_html
    assert "truncated" in res_html
    assert "No features returned." in Result()._repr_html_()


class _IndexWithoutName:
    nlevels = 1
    names = (None,)

    def map(self, _convert: Any) -> _IndexWithoutName:
        return self

    def set_names(self, _names: list[Any]) -> _IndexWithoutName:
        return self


class _FrameWithoutColumns:
    dtypes: ClassVar[dict[str, Any]] = {}
    index = _IndexWithoutName()

    def copy(self, *, deep: bool) -> _FrameWithoutColumns:
        return self

    def rename(self, *, columns: dict[str, str]) -> _FrameWithoutColumns:
        return self


def test_explore_uses_lonboard_or_geopandas_renderer(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeGdf(_FrameWithoutColumns):
        def explore(self, **kwargs: Any) -> dict[str, Any]:
            return {"renderer": "geopandas", "kwargs": kwargs}

    fake_gdf = _FakeGdf()
    monkeypatch.setattr("honua_sdk.models._query.Result.to_geodataframe", lambda self, **kw: fake_gdf)
    monkeypatch.setitem(
        sys.modules,
        "lonboard",
        types.SimpleNamespace(viz=lambda gdf, **kw: {"renderer": "lonboard", "gdf": gdf, "kwargs": kw}),
    )

    result = Result(features=(QueryFeature(id=1, properties={"name": "A"}),))
    assert result.explore(zoom=10) == {"renderer": "lonboard", "gdf": fake_gdf, "kwargs": {"zoom": 10}}
    assert result.explore(renderer="geopandas", column="name") == {"renderer": "geopandas", "kwargs": {"column": "name"}}
    with pytest.raises(ValueError, match="Unsupported explore renderer"):
        result.explore(renderer="unknown")

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"features": [{"attributes": {"OBJECTID": 1, "name": "A"}}]})

    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(handler)) as client:
        widget = client.layer("maui-zoning", 2).explore(where="1=1", zoom=8)
        assert widget["renderer"] == "lonboard"
        assert widget["kwargs"] == {"zoom": 8}


def test_explore_falls_back_and_names_viz_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeGdf(_FrameWithoutColumns):
        def explore(self, **kwargs: Any) -> dict[str, Any]:
            return {"renderer": "geopandas", "kwargs": kwargs}

    fake_gdf = _FakeGdf()
    monkeypatch.setattr("honua_sdk.models._query.Result.to_geodataframe", lambda self, **kw: fake_gdf)

    real_import = builtins.__import__

    def block_lonboard(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "lonboard":
            raise ImportError("No module named 'lonboard'")
        return real_import(name, *args, **kwargs)

    monkeypatch.delitem(sys.modules, "lonboard", raising=False)
    monkeypatch.setattr(builtins, "__import__", block_lonboard)

    result = Result(features=(QueryFeature(id=1, properties={"name": "A"}),))
    assert result.explore(column="name") == {"renderer": "geopandas", "kwargs": {"column": "name"}}
    with pytest.raises(ImportError, match="honua-sdk\\[viz\\]"):
        result.explore(renderer="lonboard")

    monkeypatch.setattr(_FakeGdf, "explore", lambda self, **kw: (_ for _ in ()).throw(ImportError("missing folium")))
    with pytest.raises(ImportError, match="honua-sdk\\[viz\\]"):
        result.explore()


@pytest.mark.anyio
async def test_async_source_explore(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_gdf = types.SimpleNamespace(explore=lambda **kw: {"renderer": "geopandas", "kw": kw})
    monkeypatch.setattr("honua_sdk.models._query.Result.to_geodataframe", lambda self, **kw: fake_gdf)
    monkeypatch.setitem(sys.modules, "lonboard", types.SimpleNamespace(viz=lambda gdf, **kw: {"renderer": "lonboard", "kw": kw}))

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"features": [{"attributes": {"OBJECTID": 1}}]})

    async with AsyncHonuaClient("https://demo.honua.io", transport=httpx.MockTransport(handler)) as client:
        widget = await client.layer("maui-zoning", 2).explore(where="1=1", color="blue")
        assert widget == {"renderer": "lonboard", "kw": {"color": "blue"}}
