---
type: guide
title: "Connect AI framework adapters and read/write local CSV and FlatGeobuf"
description: "Mount governed Honua agent tools into LangChain, PydanticAI, and MCP servers with zero hard dependencies, and read/write local geospatial CSV and FlatGeobuf files into Honua Result objects."
resource: "https://pypi.org/project/honua-sdk/"
tags: [agent-tools, langchain, pydantic-ai, mcp, csv, flatgeobuf, io]
---
# AI Framework Adapters and Local Geospatial I/O

> **Agent safety baseline:** Read [Build safe AI agent tools with `honua_sdk.agent_tools`](agent-tools.md) first for the core `AgentSafetyPolicy` defaults (read-only by default, feature caps, response byte budgets, SSRF checks, and credential scrubbing).

Two focused subpackages connect Honua data workflows to Python AI frameworks and local
geospatial files without adding hard dependencies to `honua-sdk`:

- `honua_sdk.agent_tools.adapters`: LangChain, PydanticAI, and Model Context Protocol (MCP) bridges
- `honua_sdk.io`: zero-dependency geospatial CSV I/O and optional-dependency FlatGeobuf I/O

## AI framework adapters (`honua_sdk.agent_tools.adapters`)

Every adapter accepts a `HonuaClient`, `AsyncHonuaClient`, `HonuaAgentToolkit`, or `ToolRegistry`
and enforces `AgentSafetyPolicy` on every tool call.

A `HonuaAgentToolkit` keeps its own policy and tools when you convert it. A `policy` in the
adapter options can only narrow them: a tool, origin, or mutation must be permitted by both
policies, the smaller row and byte limits apply, and every confirmation either policy requires
is asked for. Converting never changes the toolkit or its registry.

A policy can require confirmation without a `confirmation_token` or `confirmation_callback` to ask
for it. If that is the adapter's policy, the confirmation of the toolkit's policy counts for both.
If the toolkit's policy requires no confirmation or cannot ask for it either, every tool that
changes something is refused. A toolkit whose own policy cannot ask refuses them too, even if the
adapter's policy can ask.

### LangChain (`to_langchain_tools`)

Requires `pip install langchain-core` (or pass a duck-typed `tool_cls` in `LangChainAdapterOptions`):

```python
from honua_sdk import HonuaClient
from honua_sdk.agent_tools import AgentSafetyPolicy
from honua_sdk.agent_tools.adapters import LangChainAdapterOptions, to_langchain_tools

policy = AgentSafetyPolicy(
    allowed_tools=frozenset({"honua_list_services", "honua_query_features"}),
    max_features=100,
)

with HonuaClient("https://demo.honua.io") as client:
    lc_tools = to_langchain_tools(
        client,
        options=LangChainAdapterOptions(policy=policy, output_format="json"),
    )
    print([tool.name for tool in lc_tools])
```

### PydanticAI (`build_pydantic_ai_tool_definitions` / `to_pydantic_ai_tools`)

`build_pydantic_ai_tool_definitions()` has zero external dependencies and returns typed
`PydanticAiToolDefinition` objects with async handlers and JSON schemas. When `pydantic-ai` is
installed (`pip install pydantic-ai`), call `to_pydantic_ai_tools()` to instantiate
`pydantic_ai.Tool` objects directly:

```python
from honua_sdk import HonuaClient
from honua_sdk.agent_tools import AgentSafetyPolicy
from honua_sdk.agent_tools.adapters import (
    PydanticAiAdapterOptions,
    build_pydantic_ai_tool_definitions,
    to_pydantic_ai_tools,
)

policy = AgentSafetyPolicy(
    allowed_tools=frozenset({"honua_list_services", "honua_describe_layer"}),
)

with HonuaClient("https://demo.honua.io") as client:
    definitions = build_pydantic_ai_tool_definitions(
        client,
        options=PydanticAiAdapterOptions(policy=policy, output_format="dict"),
    )
    print([(defn.name, defn.mutating) for defn in definitions])

    pai_tools = to_pydantic_ai_tools(client, options=PydanticAiAdapterOptions(policy=policy))
    print([tool.name for tool in pai_tools])
```

### MCP server bridge (`create_mcp_tool_handlers` / `register_mcp_tools`)

`create_mcp_tool_handlers()` builds zero-dependency governed async handlers with MCP JSON
schemas. `register_mcp_tools()` mounts them on a high-level server (`FastMCP` in `mcp` 1.x,
`MCPServer` in `mcp` 2.x) or on a low-level `mcp.server.lowlevel.Server`. The `ai` extra installs
a supported version, `mcp>=1.21.1,<3`.

A `ToolRegistry` without an `executor` offers no tools, because none of them could run.

Clients see each tool's title, full input schema, and `readOnlyHint` / `destructiveHint`. A
refused or failed call returns an MCP result with `isError: true` and the error envelope in
`structuredContent`. Registration raises `ValueError` and changes nothing when a `FastMCP` or
`MCPServer` already has a tool with one of the names. A low-level server keeps the tools it
has: both sets are listed and callable, and a repeated name fails the request to list them. A custom server applies its own rule for a
repeated name. It receives only the options its `add_tool()`
or `tool()` accepts, and `omitted_hints` on the result names what it could not carry, for example
`("readOnlyHint", "destructiveHint")`:

```python
from mcp.server import MCPServer  # with mcp 1.x: from mcp.server.fastmcp import FastMCP as MCPServer

from honua_sdk import HonuaClient
from honua_sdk.agent_tools import AgentSafetyPolicy
from honua_sdk.agent_tools.adapters import (
    McpAdapterOptions,
    create_mcp_tool_handlers,
    register_mcp_tools,
)

policy = AgentSafetyPolicy(
    allowed_tools=frozenset({"honua_list_services", "honua_query_features"}),
    max_features=50,
)

with HonuaClient("https://demo.honua.io") as client:
    handlers = create_mcp_tool_handlers(client, options=McpAdapterOptions(policy=policy))
    print("Registered MCP handlers:", sorted(handlers))

    mcp_server = MCPServer("honua")
    registered = register_mcp_tools(mcp_server, client, options=McpAdapterOptions(policy=policy))
    print("Mounted MCP tools:", sorted(registered))
```

## Local geospatial CSV, FlatGeobuf and GeoParquet (`honua_sdk.io`)

`honua_sdk.io` reads and writes local files using the same `Result[QueryFeature]` model returned
by `Source.query()`, so local datasets plug straight into downstream analysis and upload
pipelines.

### Zero-dependency geospatial CSV (`read_csv_features` / `write_csv_features`)

Supports automatic detection (or explicit configuration via `CsvReadOptions`) of `lat`/`lon`
columns or WKT geometry columns (`wkt`, `geom`, `geometry`, `the_geom`), and writes features
in `"wkt"`, `"latlon"`, or `"none"` geometry modes:

```python
import io

from honua_sdk.io import (
    CsvReadOptions,
    CsvWriteOptions,
    read_csv_features,
    write_csv_features,
)

sample_csv = "site_id,name,latitude,longitude\nS1,Honolulu Harbor,21.3099,-157.8581\nS2,Kailua Bay,21.4022,-157.7394\n"

result = read_csv_features(
    io.StringIO(sample_csv),
    options=CsvReadOptions(id_column="site_id"),
)
print("Loaded features:", len(result.features), "extent:", result.extent)

wkt_buffer = io.StringIO()
written = write_csv_features(
    result,
    wkt_buffer,
    options=CsvWriteOptions(geometry_mode="wkt", wkt_column="geom_wkt"),
)
print("Wrote rows:", written)
print(wkt_buffer.getvalue())
```

### Optional FlatGeobuf (`read_flatgeobuf` / `write_flatgeobuf`)

Every reader gives each feature the coordinate system that the file states, and every
writer and conversion keeps it. `write_flatgeobuf` labels the file with that system. Set
`FlatGeobufWriteOptions(crs=...)` only for features that state none, such as ones you built
yourself. Without either, the file has no coordinate system. An integer, a boolean or a
missing value is stored as it is, and so are bytes, for which `pyogrio` also needs
`honua-sdk[arrow]`. A column whose values fit no single type is written as text, and so are
times with parts of a millisecond. A FlatGeobuf file with a missing or empty geometry has no
spatial index. Geometries with heights must all have one type.

A CSV file cannot state a coordinate system, except by the `SRID=` prefix of EWKT. Columns
called latitude and longitude are read as EPSG:4326. For any other CSV file, pass
`CsvReadOptions(crs=...)`.

FlatGeobuf support uses `pyogrio` or `fiona` lazily (`pip install pyogrio` with
`honua-sdk[geopandas]`, or `pip install fiona`). `FlatGeobufReadOptions` supports spatial
bounding-box pushdown (`bbox`), column projection (`columns`), and `max_features`.
With `pyogrio`, install `honua-sdk[arrow]` too if an integer column can hold nulls: without
it such a column is read as floating-point numbers, which cannot hold every integer above 2^53:

```python
from pathlib import Path

from honua_sdk.io import (
    FlatGeobufReadOptions,
    FlatGeobufWriteOptions,
    read_flatgeobuf,
    write_flatgeobuf,
)

# `result` holds the features read from CSV in the previous example.
fgb_path = Path("stations.fgb")
write_flatgeobuf(result, fgb_path, options=FlatGeobufWriteOptions(spatial_index=True))
subset = read_flatgeobuf(
    fgb_path,
    options=FlatGeobufReadOptions(bbox=(-158.0, 21.2, -157.7, 21.35), columns=("name",), max_features=100),
)
print([feature.properties["name"] for feature in subset.features])
```

### GeoParquet (`read_geoparquet`)

`read_geoparquet` reads a GeoParquet file, or the bytes that
`client.query_parquet(..., as_table=False)` returns. It needs `honua-sdk[arrow,geometry]`.

### Filter, time range and order

`FlatGeobufReadOptions` and `GeoParquetReadOptions` select and order the rows of a file in the same way:

```python
from honua_sdk.io import FlatGeobufReadOptions

options = FlatGeobufReadOptions(
    where="status = 'open' AND depth BETWEEN 2 AND 10",
    bbox=(-158.0, 21.2, -157.7, 21.35),
    time_field="observed_at",
    time_range=("2026-02-01T00:00:00Z", "2026-08-01T00:00:00Z"),
    order_by="depth asc, station_id desc",
    max_features=100,
)
```

- `where` accepts comparisons, `IN`, `BETWEEN`, `LIKE` and `IS NULL`, joined by `AND`, `OR` and `NOT`.
  Values are numbers, `'text'`, `TRUE`, `FALSE`, `DATE '2026-02-01'` and `TIMESTAMP '2026-02-01 08:30:00'`.
  A row whose test depends on a null is left out, as in SQL.
- `bbox` uses the coordinates of the file. A box over the antimeridian runs from a positive to a
  negative longitude, such as `(177, -20, -178, -16)`.
- `columns` names the columns to return, in the letter case of the file.
- `time_range` includes both bounds; `None` leaves a side open. A time without an offset is UTC.
- `order_by` puts a null above every value. Text sorts by code point.
- `max_features` applies after the selection and the order.

A column that the file does not have, or a filter that the reader cannot apply, raises `ValueError`.
The columns are compared with the rows inside `bbox`, so a box without rows returns none and raises nothing.

## Runnable example

Run the offline AI adapters and local geospatial I/O walkthrough with zero external server or
optional packages required:

```bash
python examples/ai_adapters_and_local_io.py
```

See [`examples/ai_adapters_and_local_io.py`](https://github.com/honua-io/honua-sdk-python/blob/trunk/examples/ai_adapters_and_local_io.py).
