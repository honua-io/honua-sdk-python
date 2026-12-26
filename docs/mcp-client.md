---
type: guide
title: "Connect to a Honua MCP endpoint with HonuaMcpClient"
description: "Authenticate, list tools, and invoke operations over Streamable-HTTP and SSE JSON-RPC 2.0 using honua_sdk.agent_tools.mcp_client."
resource: "https://pypi.org/project/honua-sdk/"
tags: [mcp, agent-tools, authentication, operations]
---
# MCP Client Guide

`HonuaMcpClient` and `AsyncHonuaMcpClient` (in `honua_sdk.agent_tools.mcp_client`)
speak the Streamable-HTTP + SSE JSON-RPC 2.0 Model Context Protocol exposed by a
Honua server's `/mcp` endpoint. Use them for typed operations and control-plane
workflows instead of exposing raw administrative endpoints directly to a model.

## Sign in and list tools

Configure `McpClientConfig` with the MCP endpoint URL and an API key, bearer
token, or `AuthProvider`. Opening the client initializes the session and caches
the session identifier header automatically:

```python
from honua_sdk.agent_tools.mcp_client import HonuaMcpClient, McpClientConfig

config = McpClientConfig(
    endpoint_url="https://demo.honua.io/mcp",
    api_key="<your-api-key>",
)

with HonuaMcpClient(config) as mcp:
    init = mcp.initialize()
    tools = mcp.list_tools()
    for tool in tools.tools:
        print(tool.name, "-", tool.description)
```

## Call a tool

Invoke a listed tool by name with a JSON-serializable argument mapping. Errors
returned by the server or transport raise `HonuaMcpError` with structured
details (`code`, `message`, `data`):

```python
from honua_sdk.agent_tools.mcp_client import HonuaMcpClient, McpClientConfig

config = McpClientConfig(
    endpoint_url="https://demo.honua.io/mcp",
    bearer_token="<your-token>",
)

with HonuaMcpClient(config) as mcp:
    mcp.initialize()
    result = mcp.call_tool("honua_list_services", {})
    print(result.structured_content or result.content)
```

## Async usage

`AsyncHonuaMcpClient` mirrors every method asynchronously:

```python
import asyncio
from honua_sdk.agent_tools.mcp_client import AsyncHonuaMcpClient, McpClientConfig

async def main() -> None:
    config = McpClientConfig(endpoint_url="https://demo.honua.io/mcp")
    async with AsyncHonuaMcpClient(config) as mcp:
        await mcp.initialize()
        listing = await mcp.list_tools()
        print([tool.name for tool in listing.tools])

asyncio.run(main())
```

## Wrapping MCP tools behind a safety policy

See [Agent Tools](agent-tools.md) for wrapping remote MCP tool definitions with
`ToolSpec.from_mcp()` and `create_mcp_tool_handlers()` so read-only defaults,
confirmation tokens, and response byte budgets are enforced on every call.
