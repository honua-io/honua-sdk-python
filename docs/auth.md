---
type: guide
title: "Authenticate a client"
description: "Static API keys, static bearer tokens and refreshable credentials: which to use, how to supply them, and how they are sent on the wire."
resource: "honua://capability/identity.oidc"
tags: [auth, api-key, oidc]
---
# Authentication

> **Native application path:** [gRPC for live data and edits; PMTiles, GeoParquet and COG through the CDN](native-data-paths.md). Start there for native Python gRPC setup, signed private URLs and regeneration after changes. OGC API and GeoServices REST examples below are compatibility workflows.

Honua SDK clients support static API keys, static bearer tokens, and refreshable
auth providers.

Static credentials are still available for simple service accounts:

```python
from honua_sdk import HonuaClient

with HonuaClient("https://honua.example", api_key="honua-api-key") as client:
    services = client.list_services()
```

For user or workload tokens that expire, use
`RefreshableBearerTokenProvider`. The SDK calls the provider before each request
and refreshes when the cached token is missing or within the configured refresh
window.

```python
# Fragment. Needs issue_token: Callable[[], dict[str, Any]]
from honua_sdk import BearerToken, HonuaClient, RefreshableBearerTokenProvider


def refresh_token() -> BearerToken:
    # Call your identity provider here.
    payload = issue_token()
    return BearerToken.from_expires_in(
        payload["access_token"],
        payload["expires_in"],
    )


auth = RefreshableBearerTokenProvider(
    refresh_token,
    refresh_window_seconds=120,
)

with HonuaClient("https://honua.example", auth_provider=auth) as client:
    services = client.list_services()
```

The same `auth_provider` argument is accepted by:

- `HonuaClient`
- `AsyncHonuaClient`
- `HonuaGeocodingClient`
- `AsyncHonuaGeocodingClient`
- `HonuaAdminClient`
- `AsyncHonuaAdminClient`

Pass one of `api_key`, `bearer_token` and `auth_provider`. The SDK refuses two
of them together with `HonuaInvalidArgumentError`, because the server would
decide which one counts. If a gateway needs an API key and a bearer token on
every request, use an `auth_provider` that returns both headers.

## Plain HTTP

Credentials are sent only over `https://`, or over `http://` to `localhost` or
a loopback address (`127.0.0.0/8`, `::1`). Constructing a client with an
`api_key`, `bearer_token` or `auth_provider` for any other `http://` base URL
raises `ValueError`, so a key is never sent in clear text by accident. This
matches the .NET SDK.

To send credentials over plain HTTP anyway, for example inside a private
network, opt in explicitly:

```python
# Fragment. Needs key: str
from honua_sdk import HonuaClient

client = HonuaClient("http://honua.internal:8080", api_key=key, allow_insecure_http=True)
```

or set `HONUA_ALLOW_INSECURE_HTTP=1` in the environment. Both are accepted by
the clients listed above and by `honua_gp.configure(...)`, which applies the
same rule to `HONUA_BASE_URL` / `HONUA_API_KEY` / `HONUA_BEARER_TOKEN` and
raises `HonuaGpConfigurationError`. Without the opt-in, an anonymous client sends no request
whose body holds a credential either, such as a data connection with a password.

## Rotation

`auth_provider` is resolved per request. This lets applications rotate API keys
or bearer tokens without reconstructing the SDK client:

```python
# Fragment. Needs current_key_from_secret_manager: Callable[[], str]
from honua_sdk import CallableAuthProvider, HonuaClient


def current_headers() -> dict[str, str]:
    return {"X-API-Key": current_key_from_secret_manager()}


with HonuaClient("https://honua.example", auth_provider=CallableAuthProvider(current_headers)) as client:
    client.list_services()
```

Auth headers are attached only to the configured base URL authority. When
redirects are enabled, a redirect to another origin gets only standard headers that hold
no credential, such as `Accept`, `Range` and `User-Agent`. A request that may have a body,
such as a sign-in form or an edit, never follows such a redirect, whatever its status, and
raises `HonuaError`. This includes a redirect from `http` to `https` on the same host, so configure
the client with the `https` address. The same error stops a
redirect whose address repeats a credential from the query of the request. If you supply
your own HTTP client, a request with a credential or a body follows no redirect. A header,
a parameter, basic authentication or a cookie without a domain of that client counts as
a credential. A cookie with a domain goes to that domain only.

A header counts as a credential when its name says so: `Authorization`, `Cookie`, a name
with a word such as token, secret or session, or one that ends in `-Key`, apart from
`Idempotency-Key` and the keys of caches.

If a gateway expects a secret under a custom header name that does not match those rules,
mark it so every transport refuses it over plain HTTP and redacts it when printed:

```python
from honua_sdk import mark_credential_header, marked_credential_headers

mark_credential_header("X-Internal-Badge")

# Or scope the mark to a single block:
with marked_credential_headers("X-Internal-Pass"):
    ...
```

A credential goes over plain HTTP only to `localhost` and loopback addresses. This
covers the arguments of the client, a header, a query or form parameter, a field such as
`password` in a JSON body, a web address in one that holds a user name or a signature, a user name in the URL, the signature in the address of a scene asset, and the token of a protected scene. Any other plain HTTP address raises `ValueError` before the request, unless you pass `allow_insecure_http=True` or set `HONUA_ALLOW_INSECURE_HTTP=1`. For `HonuaGrpcClient` the argument is `insecure=True`. The attributes of the features that you write are your data and never count as credentials.

A parameter called just `token` counts everywhere except in a request for a STAC or OGC API
list, whose path ends in `search`, `items` or `collections`: there it marks a page. The
`token` in the address that `connect_source()` gets counts for those lists too.

A printed configuration, request or description shows `[REDACTED]` in place of a credential. The rows of a layer are printed as they are.

The realtime client, over WebSockets and server-sent events,
and `HonuaMcpClient` never follow a redirect, whatever HTTP client you supply.

gRPC follows the same rule. Calls carry the credential to the host and port of
the base URL only. When gRPC has an address of its own, name it when you create
the client, with `grpc_target`. A layer, a `client.grpc(target=...)` call or a
discovery reply that names any other address raises `HonuaError` before a call
is made. A target that is not a host with an optional port raises `ValueError`:

```python
with HonuaClient("https://honua.example", api_key="...", grpc_target="honua.example:8081") as client:
    client.layer("parcels", 0, protocol="grpc").query(limit=10)
```

Entries that you pass to `client.grpc(extra_metadata=...)` go to that address only as well, also from
a client without a credential. An entry that holds a credential, such as a cookie, needs TLS, a
loopback address or `allow_insecure_http=True`, as the credential of the client does.

When the base URL has a path, such as `https://honua.example/gis`, gRPC calls go
under that path too. An address in `grpc_target` has no path.

## Sign-in with a redirect

`OAuth2PkceAuthProvider.exchange_callback_url()` takes the address that the browser was
sent back to and checks its `state`. If you read the query yourself, pass both values to
`exchange_code()`, which refuses a code without its state:

```python
# Fragment. Needs provider: OAuth2PkceAuthProvider; pending: PkceAuthorizationRequest; query: dict[str, str]
provider.exchange_code(query["code"], pending, received_state=query.get("state"))
```

If your web framework has already compared the state, pass
`received_state=StateCheck.DONE_BY_CALLER`, from `honua_sdk.auth`.

## Revocation

Use `RefreshableBearerTokenProvider.revoke()` when a logout, token revocation,
or incident response flow invalidates the current token. The provider calls the
optional revocation hook with the cached token and clears the token store. The
OAuth providers call their revocation endpoint in the same way. If the hook or the
endpoint fails, the tokens are cleared all the same and `revoke()` raises the error.

```python
# Fragment. Needs revoke_with_identity_provider: Callable[[str], None]
def revoke_token(token: BearerToken) -> None:
    revoke_with_identity_provider(token.access_token)


auth = RefreshableBearerTokenProvider(refresh_token, revoke=revoke_token)
with HonuaClient("https://honua.example", auth_provider=auth) as client:
    client.list_services()
auth.revoke()
```

The next request refreshes a new token through the configured refresh callback.

## Storage

The SDK default token store is in memory only. This avoids writing bearer tokens
to plaintext files and keeps process lifetime explicit.

For persistent tokens, adapt a secure system to the `TokenStore` protocol:

- macOS Keychain, Windows Credential Manager, or libsecret through a package
  such as `keyring`
- a cloud secret manager
- a workload identity cache owned by the deployment platform

Save the whole `BearerToken`. Its `refresh_token` is the one that renews it, and
many issuers replace it with each renewal and refuse the one before. A new
provider with the same store continues from there, also when you configure another
`initial_refresh_token`. Clear the store before you switch to a new sign-in.

Do not store long-lived bearer tokens in source-controlled files, shell history,
or unencrypted dotfiles. Prefer short-lived access tokens plus refresh or
workload identity credentials.

## Failure Modes

- A token is renewed shortly before it expires. If that fails while the token is
  still valid, the SDK keeps using it and tries again a few seconds later. Once
  the token has expired, the failure propagates before the request is sent.
- After an HTTP `401` the SDK renews the token once, for all the requests that
  were refused, and sends the request again. If the renewal fails, you get the
  server's own answer as `HonuaAuthError`. A sign-in header that the call
  states itself is never replaced: if it stands in for the header of the client, the call
  is not sent again.
- An HTTP `403` response is raised as `HonuaAuthError` and is not retried.
- While `poll_for_token` waits for a device sign-in, a lost connection, a `429` or
  a server error slows the polling down and does not end it.
- Retry remains limited to transient statuses such as `429`, `502`, and `503`.
- If a token is revoked server-side, call `auth.revoke()` or
  `auth.refresh()` before retrying with new credentials.
