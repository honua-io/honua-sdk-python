# Honua Python SDK

> Python clients for Honua Server. `honua-sdk` reads and edits map data, `honua-admin` administers a server, and `honua-gp` runs geoprocessing scripts.

- Requires Python 3.11 or later.
- For a new application, use gRPC for live data and edits, and PMTiles, GeoParquet and COG files through the CDN for public, read-heavy data. The calls on `Source` also work with existing REST services.
- The functions and methods under "Public API" are the stable set. Do not guess a name that is missing there; look for it in the documentation.
- Each `Async…` client has the methods of its synchronous twin; await them.

## Install

```bash
pip install honua-sdk                 # features, scenes, geocoding, files
pip install "honua-sdk[grpc]"         # native gRPC client
pip install "honua-sdk[geopandas]"    # GeoDataFrames
pip install honua-admin               # server administration
```

## Sign in

Pass one of these to `connect()`, `HonuaClient` or `HonuaAdminClient`. A public service needs none.

- `api_key="..."`: an API key.
- `bearer_token="..."`: an access token that you already have.
- `auth_provider=...`: a provider that refreshes tokens, for example `RefreshableBearerTokenProvider`.

Read credentials from the environment. Never write them into source code.

## First program

```python
import os

from honua_sdk import connect

with connect(os.environ["HONUA_BASE_URL"], api_key=os.environ.get("HONUA_API_KEY")) as client:
    layer = client.layer(os.environ["HONUA_SERVICE_ID"], int(os.environ["HONUA_LAYER_ID"]))
    result = layer.query(where="1=1", fields=["*"], limit=5)
    for feature in result.features:
        print(feature.id, feature.properties)
```

To try it without a server of your own, set `HONUA_BASE_URL=https://demo.honua.io`, `HONUA_SERVICE_ID=maui-zoning` and `HONUA_LAYER_ID=2`.

## One call per job

- Connect and discover what the server offers: {honua_sdk:connect}
- List published services: {honua_sdk:HonuaClient.list_services}
- Open a layer: {honua_sdk:HonuaClient.layer}
- Read its fields and extent: {honua_sdk:Source.schema}
- Query rows, up to a limit: {honua_sdk:Source.query}
- Read every row: {honua_sdk:Source.query_all}
- Load a GeoDataFrame: {honua_sdk:Source.to_geodataframe}
- Add, update or delete rows: {honua_sdk:Source.apply_edits}
- Stream live rows over gRPC: {honua_sdk.grpc:HonuaGrpcClient.query_features_stream}
- Edit rows over gRPC: {honua_sdk.grpc:HonuaGrpcClient.apply_edits}
- Read a PMTiles archive: {honua_sdk:HonuaClient.pmtiles}
- Find an address: {honua_sdk:HonuaGeocodingClient.forward_geocode}
- Run a geoprocessing job: {honua_sdk.geoprocessing:HonuaGeoprocessing.execute}
- List 3D scenes: {honua_sdk.protocols:SceneClient.list_scenes}
- Give tools to an AI agent: {honua_sdk.agent_tools:HonuaAgentToolkit}
- Publish a layer: {honua_admin:HonuaAdminClient.publish_layer}

`Source` queries take `where`, `fields`, `include_geometry`, `crs`, `ids`, `order_by`, `bbox`, `limit`, `offset` and `page_size`.
