---
type: guide
title: "Repoint Portal /sharing/rest workflows"
description: "Authenticate, discover catalog entries, and open GeoServices FeatureServer endpoints through the Honua Portal facade in sync and async Python."
tags: [python, portal, sharing-rest, geoservices, migration]
---
# Repoint Portal `/sharing/rest` workflows

> **Native application path:** [gRPC for live data and edits; PMTiles, GeoParquet and COG through the CDN](native-data-paths.md). The Portal facade client below is for repointing existing `/sharing/rest` migration and automation workflows onto Honua.

`HonuaPortalClient` (generated synchronous client) and `AsyncHonuaPortalClient` (asynchronous source of truth) wrap the Honua `/sharing/rest` Portal facade without duplicating wire semantics. You can instantiate them directly from either a Honua root URL or a `/sharing/rest` URL, or reach them from an existing `HonuaClient` / `AsyncHonuaClient` via `.portal()`.

## URL normalization

Pass either the server root URL or the `/sharing/rest` URL — including reverse-proxy sub-paths or trailing slashes. `normalize_portal_url` resolves both to `<root>/sharing/rest` and rejects embedded credentials, query strings, and fragments:

```python
from honua_sdk.protocols import normalize_portal_url

assert normalize_portal_url("https://honua.example") == "https://honua.example/sharing/rest"
assert normalize_portal_url("https://honua.example/sharing/rest/") == "https://honua.example/sharing/rest"
assert normalize_portal_url("https://honua.example/gis/sharing/rest") == "https://honua.example/gis/sharing/rest"
```

## Authenticate, discover, and open a Feature Service (sync)

`generate_token` posts form-encoded credentials to `/sharing/rest/generateToken`, stores the issued token on the client, and preserves the server contract that `expires` is **Unix milliseconds** (`credential.expires` / `credential.expires_at_ms`), with `credential.expires_at` converting to a UTC `datetime` and `credential.to_bearer_token()` adapting to `honua_sdk.auth.BearerToken`.

```python
from honua_sdk.protocols import HonuaPortalClient

with HonuaPortalClient("https://honua.example") as portal:
    info = portal.info()
    credential = portal.generate_token("alice", "secret")
    print("Expires (Unix ms):", credential.expires)

    self_doc = portal.portal_self()
    print("Signed in as:", self_doc.user.username if self_doc.user else "anonymous")

    for entry in portal.search_all("type:Feature Service", page_size=25):
        if entry.url and entry.url.endswith("/FeatureServer"):
            with portal.open_feature_service(entry) as opened:
                meta = opened.feature_server.metadata()
                layer_id = meta["layers"][0]["id"]
                page = opened.feature_server.query(layer_id, where="1=1")
                print(entry.title, len(page.get("features", [])))
```

`open_feature_service` resolves the entry's FeatureServer URL (supporting root services, folder-qualified services, sub-path deployments, and layer-suffixed URLs), refuses cross-origin or scheme-downgraded URLs, and returns a `PortalFeatureService` whose `.feature_server` carries the Portal token via `Authorization: Bearer`.

## Asynchronous usage and `HonuaClient.portal()`

Every operation has an identical async counterpart on `AsyncHonuaPortalClient`, and existing data-plane clients expose `.portal(token=...)` to reuse the underlying HTTP session:

```python
from honua_sdk import AsyncHonuaClient

async with AsyncHonuaClient("https://honua.example") as client:
    portal = client.portal()
    await portal.generate_token("alice", "secret")
    first_page = await portal.search("roads", start=1, num=25)
    entry = await portal.item(first_page.results[0].id)
    async with await portal.open_feature_service(entry) as opened:
        result = await opened.feature_server.query(0, where="1=1")
```

## Error handling and security defaults

- The Portal facade is an opt-in server surface (off by default; endpoints return `404` when disabled) that relies on the optional server capabilities `identity.portal-sharing` and `identity.portal-token`. Because it is optional and negotiated at runtime, it does not raise the SDK's base `release/sdk-capability-baseline.json` floor.
- Protocol error envelopes (`{"error": {"code", "message", "details"}}`) returned with HTTP 200 or 4xx/5xx map onto `HonuaHttpError`, with auth/token codes (`401`, `403`, `498`, `499`) raising `HonuaAuthError` and `429` raising `HonuaRateLimitError`. An error without a numeric code raises `HonuaResponseError`.
- Sending credentials (including `generate_token`, a pre-supplied `token=`, or per-request `PortalRequestOptions(token=...)` / `PortalSearchOptions(token=...)`) over plain `http://` to a non-loopback host is refused unless `PortalClientConfig(allow_insecure_http=True)` or `HONUA_ALLOW_INSECURE_HTTP=1` is set.
- `open_feature_service` enforces same-origin validation against the configured Portal authority so tokens are never forwarded to an untrusted host.
- When you supply your own `httpx.Client` or `httpx.AsyncClient` via `PortalClientConfig(client=...)`, the service client returned by `open_feature_service` carries over its transport, timeout, and non-credential default headers. Credential headers from the supplied client are not copied when `open_feature_service` attaches its own Portal token.

## Live proof against `portal-compat.yaml`

An opt-in integration proof in `tests/integration/test_portal_compat.py` targets a `honua-server` deployment seeded with `tests/seed/portal-compat.yaml` (`PORTAL_FACADE_SEED_CONTRACT.md`):

```bash
HONUA_PORTAL_URL=http://localhost:8080 \
  HONUA_PORTAL_USERNAME=alice HONUA_PORTAL_PASSWORD=secret \
  python3 -m pytest tests/integration/test_portal_compat.py --run-integration -q
```
