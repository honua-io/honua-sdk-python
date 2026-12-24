---
type: reference
title: "Retry and timeout behaviour"
description: "What the retry transport retries, what it refuses to retry, how backoff is calculated, and which timeouts apply where."
tags: [retries, timeouts, transport]
---
# Retries and Timeouts

> **Native application path:** [gRPC for live data and edits; PMTiles, GeoParquet and COG through the CDN](native-data-paths.md). Start there for native Python gRPC setup, signed private URLs and regeneration after changes. OGC API and GeoServices REST examples below are compatibility workflows.

This deep-dive explains how the Honua SDK's retry transport behaves, what
counts as a transient failure, how `Retry-After` is honoured, and how to
override timeouts and retry budgets on a per-call or per-clone basis.

The retry transports (`RetryTransport`, `AsyncRetryTransport`) and the
`parse_retry_after` helper are re-exported from the public
`honua_sdk.http` module. The implementation lives in
`honua_sdk._retry_core` (pure policy) plus the sync and async retry
transports; both share the policy verbatim.

## Defaults at a glance

| Knob | Default | Source |
|------|---------|--------|
| `max_retries` | `3` | `_DEFAULT_MAX_RETRIES` |
| `retry_methods` | `{GET, HEAD, PUT, DELETE, OPTIONS}` | `_DEFAULT_RETRY_METHODS` |
| `retry_statuses` | `{429, 502, 503, 504}` | `_DEFAULT_RETRY_STATUSES` |
| `backoff_initial` | `0.5` s | `_DEFAULT_INITIAL_BACKOFF` |
| `backoff_max` | `5.0` s | `_DEFAULT_MAX_BACKOFF` |
| `jitter` | `True` (full-jitter) | `RetryTransport.__init__` |
| `timeout` | `30.0` s | `HonuaClient.__init__` |

## Idempotency gating

Only requests whose HTTP method is in `retry_methods` are retried. By
default the set is the idempotent five (`GET`, `HEAD`, `PUT`, `DELETE`,
`OPTIONS`) so mutations through `POST` are never silently duplicated.

A connection that is lost before the answer or while its body arrives counts as a
transient failure. A response that you read as a stream is not requested again once
its body has started.

Callers can opt `POST` in:

```python
from honua_sdk import HonuaClient
from honua_sdk.http import RetryTransport
import httpx

transport = RetryTransport(
    httpx.HTTPTransport(),
    retry_methods=frozenset({"GET", "HEAD", "PUT", "DELETE", "OPTIONS", "POST"}),
)
client = HonuaClient("https://example.com", transport=transport)
```

A transport that retries `POST` adds one `Idempotency-Key` (a fresh `uuid4().hex`)
to each write that carries none, and sends the same key with every attempt. The
server then applies the write once, even when the first reply is lost. This holds
for `HonuaClient`, `HonuaAdminClient` and their async forms, whether you pass the
retry transport as `transport=` or inside your own `client=`.

The key covers the attempts of one call. To repeat a call yourself, for example
after a restart, pass the same `idempotency_key` to both calls. The server
remembers a key for 24 hours after it applied the write. Later than that, read the
data first, because a repeat with the same key is a new write. Queued offline
edits do this for you: see [Offline Replica Sync](offline-replica-sync.md).

### Reads over gRPC

The reads of a gRPC source, such as `query()`, `stream()` and `schema()`, are repeated
up to `max_retries` times while the server is unavailable or too slow. A stream is
opened again only when it fails before its first page, because your code may have used
the rows of that page. A client from `client.grpc()` sends each call once.

### Edits over gRPC

`Source.apply_edits` on a gRPC source repeats an edit whose reply is lost when you
pass an `idempotency_key`. It sends the same key each time, up to `max_retries` more
times. Without a key it sends the edit once. When no reply arrives, the call raises
[`HonuaGrpcTransportError`][honua_sdk.errors.HonuaGrpcTransportError], or
[`HonuaGrpcTimeoutError`][honua_sdk.errors.HonuaGrpcTimeoutError] when the time limit
passed. The edit may have been applied, so read the data before you repeat it. Both
errors are also a `HonuaTransportError`, as for an edit over HTTP.

## Proxies

A client that you create without `client=` or `transport=` reads the usual
environment variables, as `httpx` does: `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY`
and `NO_PROXY`, in upper or lower case. This holds for `HonuaClient`,
`HonuaAdminClient`, the portal and geocoding clients, their async forms, and the
gRPC clients that they open. The variables are read before the first request to
a host that is not loopback. Native gRPC supports only an `http://`
proxy: with any other kind it logs an error and connects directly. Its own
`grpc_proxy` variable comes first. `honua doctor` and the diagnostics functions
always connect directly.

- Credentials still go only to the host and port of `base_url`. For an `https://`
  server the proxy forwards an encrypted tunnel and does not see them. For an `http://`
  server, which needs `allow_insecure_http=True`, the proxy can read them.
- Requests to `localhost` and loopback addresses never use the proxy.
- A SOCKS proxy needs `pip install "httpx[socks]"`.

To name the proxy in code, or to give it a private certificate authority, pass a
transport. The SDK keeps its retries and its sign-in handling, and it does not
read the environment variables:

```python
import httpx
from honua_sdk import HonuaClient

client = HonuaClient(
    "https://honua.example",
    api_key="honua-api-key",
    transport=httpx.HTTPTransport(proxy="http://proxy.example:3128"),
)
```

Use `httpx.AsyncHTTPTransport(proxy=...)` for an async client. gRPC-Web, the default
for an `https://` server, uses the same transport, or the connections of `client=`.
Native gRPC cannot use either: name its proxy in the `grpc_proxy` variable.

The realtime client opens WebSockets with the `websockets` package, which reads the
proxy variables from version 15 on. It also connects to loopback addresses directly.

## Transport-exception retries

In addition to retriable status codes, the transport retries the
following `httpx` exception classes (defined in
`_RETRIABLE_TRANSPORT_EXCEPTIONS`):

- `httpx.ConnectError`
- `httpx.ReadError`
- `httpx.WriteError`
- `httpx.RemoteProtocolError`
- `httpx.PoolTimeout`
- `httpx.ProxyError`
- `httpx.TimeoutException` (parent of `ConnectTimeout`, `ReadTimeout`,
  `WriteTimeout`, `PoolTimeout`)

These are surfaced to callers as
[`HonuaTransportError`][honua_sdk.errors.HonuaTransportError] (or
[`HonuaTimeoutError`][honua_sdk.errors.HonuaTimeoutError] for the timeout
subclasses) once the retry budget is exhausted.

## Backoff math and jitter

For retry attempt `n` (0-indexed), the cap is:

```
cap = min(backoff_initial * 2**n, backoff_max)
```

With the defaults this is the schedule `0.5s, 1.0s, 2.0s, 4.0s, 5.0s, ...`
(capped at `5.0s`).

When `jitter=True` (default) the actual sleep is drawn from
`random.uniform(0, cap)` — known as *full-jitter*. When `jitter=False`
the deterministic `cap` value is used verbatim. The attempt counter
resets on each new request.

## `Retry-After`

When the server responds with `Retry-After`, the parsed value is honoured
(and is **never** jittered) but is **clamped to `backoff_max`** (default
`5.0s`) so a large server-sent header cannot block far longer than the
configured ceiling. Both forms from RFC 7231 are supported (see
`parse_retry_after` re-exported via `honua_sdk.http`):

- delta-seconds: `Retry-After: 3` → 3.0 seconds; `Retry-After: 120` is
  clamped to `backoff_max` (→ 5.0 seconds with the defaults).
- HTTP-date: `Retry-After: Wed, 21 Oct 2026 07:28:00 GMT` →
  `min(max(0, target - now), backoff_max)` in seconds. A date in the past
  becomes `0.0`.

Unparseable values fall back to the exponential backoff above.

## Per-call options

Every public client method accepts three per-call overrides:

| Option | Effect |
|--------|--------|
| `timeout` | Forwarded to the underlying `httpx` request as a per-request timeout. For gRPC, see [below](#timeouts-over-grpc). |
| `extra_headers` | Merged onto the request headers (lower precedence than `idempotency_key`). Over gRPC they are call metadata, and they are refused for a source whose `grpc_target` is another server than the client's. |
| `idempotency_key` | Sets the `Idempotency-Key` request header. |

A gRPC source sends both kinds of header as call metadata, with lower-case names.

```python
result = client.list_services(timeout=5.0, extra_headers={"X-Trace": "abc"})
```

### Timeouts over gRPC

A gRPC source and `client.grpc()` use the timeout of the client, or the one that
you pass to the call. Each request for a page, and each edit, must finish within
it. A stream (`stream()`, `query_all()`, `iter_arrow()`) may last as long as it
needs: the timeout limits the wait for each message, and the time that your own code
spends between rows does not count. Over gRPC-Web, the default for an `https://`
server, it limits the time that the connection is silent. An `httpx.Timeout` counts
by its `read` limit, and
`httpx.Timeout(None)` sets no limit.

## `with_options()` — sticky overrides

Use [`HonuaClient.with_options`][honua_sdk.HonuaClient.with_options] when
you want a clone that applies the same overrides across many requests:

```python
fast_client = client.with_options(timeout=2.0)
slow_client = client.with_options(timeout=60.0, max_retries=10)
```

Behaviour notes:

- **One HTTP client.** A clone made with `timeout=` or `max_retries=` uses the
  original's `httpx.Client` and connection pool, also when you supplied that
  client with `client=`. The timeout applies to each request and can be
  shorter or longer than the original's. The geocoder and the portal client
  that you get from the clone use the same overrides.
- **Closing.** The clone does not own the shared `httpx.Client`: `close()` on
  the clone is a no-op. The original's `close()` (or context-manager exit)
  closes the connection pool, unless you supplied the client.
- **`base_url`.** A clone made with `base_url=` owns a new `httpx.Client`, so
  close it separately. If you supplied the original's `httpx.Client`,
  `with_options(base_url=...)` raises `ValueError`, because the SDK cannot copy
  the proxy, certificates and headers of your client. Build a second client
  with an `httpx.Client` for that base URL.
- **`max_retries` overrides** are forwarded to the retry transport via
  `request.extensions["honua_max_retries"]`, so they apply to
  a shared `httpx.Client`. They have no effect on a client that you supplied
  without the SDK's `RetryTransport`.

## Worked recipes

### Honor server-provided `Retry-After`

No code required — `Retry-After` is honoured automatically. To inspect
the parsed value on a 429 that escaped the retry budget:

```python
from honua_sdk import HonuaRateLimitError

try:
    client.list_services()
except HonuaRateLimitError as exc:
    print(f"rate limited; server asked for {exc.retry_after}s")
```

### Opt POST into retries with an explicit idempotency key

```python
# Fragment. Needs client: HonuaClient; geom: dict[str, Any]
result = client.apply_edits(
    "parcels",
    layer_id=0,
    adds=[{"attributes": {"name": "lot-42"}, "geometry": geom}],
    idempotency_key="apply-2026-05-21-batch-001",
)
```

If you opt POST into `retry_methods` and omit `idempotency_key`, the retry
transport generates a fresh `uuid4().hex` per call.

### Tighten timeout for a single hot path

```python
# Fragment. Needs client: HonuaClient; descriptor: SourceDescriptor
from honua_sdk import Pagination, Query

preview = client.with_options(timeout=2.0)
features = preview.source(descriptor).query(Query(where="1=1", pagination=Pagination(limit=10)))
```

Because `2.0 < 30.0`, this builds an independent clone. Close it (or
use a `with` block) when you're done.

### Retry on `ConnectError` but not on 4xx

The default policy already does this: only `429, 502, 503, 504` retry;
all other 4xx responses surface immediately as
[`HonuaHttpError`][honua_sdk.errors.HonuaHttpError] subclasses, and
`ConnectError` is in `_RETRIABLE_TRANSPORT_EXCEPTIONS`. To narrow
further (e.g. retry transport errors only, no status retries):

```python
from honua_sdk.http import RetryTransport
import httpx

transport = RetryTransport(
    httpx.HTTPTransport(),
    retry_statuses=frozenset(),  # disable status-driven retries
)
client = HonuaClient("https://example.com", transport=transport)
```

## See also

- [Pagination](pagination.md) — Source pagination signals and iterator vs
  collected patterns.
- [Errors][honua_sdk.errors.HonuaError] — exception hierarchy raised by
  the SDK transport layer.
- [Core client model](core-client.md) — broader configuration tour.
