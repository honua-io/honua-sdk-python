"""Columnar dependencies stay optional until a columnar query is requested."""
from __future__ import annotations

import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, _columnar


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def missing_arrow(monkeypatch):
    def missing(_):
        raise ImportError("missing pyarrow")
    monkeypatch.setattr(_columnar.importlib, "import_module", missing)


@pytest.mark.parametrize("method", ["query_arrow", "query_parquet"])
def test_missing_arrow_dependency(method, missing_arrow):
    with HonuaClient("https://example.test") as client:
        with pytest.raises(ImportError, match=r"honua-sdk\[arrow\]"):
            getattr(client, method)("demo", 0)


@pytest.mark.anyio
@pytest.mark.parametrize("method", ["query_arrow", "query_parquet"])
async def test_async_missing_arrow_dependency(method, missing_arrow):
    async with AsyncHonuaClient("https://example.test") as client:
        with pytest.raises(ImportError, match=r"honua-sdk\[arrow\]"):
            await getattr(client, method)("demo", 0)
