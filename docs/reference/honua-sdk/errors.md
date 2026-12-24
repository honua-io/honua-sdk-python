---
type: reference
title: "honua-sdk errors"
description: "Generated API reference for the exception hierarchy the data-plane client raises."
resource: "https://pypi.org/project/honua-sdk/"
tags: [api-reference, errors]
---
# honua-sdk › Errors

The SDK raises a focused hierarchy rooted at
[`HonuaError`][honua_sdk.errors.HonuaError]. HTTP-shaped failures derive
from [`HonuaHttpError`][honua_sdk.errors.HonuaHttpError], with
[`HonuaAuthError`][honua_sdk.errors.HonuaAuthError] (401/403) and
[`HonuaRateLimitError`][honua_sdk.errors.HonuaRateLimitError] (429) as
the two specialized HTTP subclasses worth catching individually. A success
response that is not a usable answer (a web page, an error report, JSON
without a required list, or data that does not fit the model) raises
[`HonuaResponseError`][honua_sdk.errors.HonuaResponseError], so an empty
result always means that the server found nothing.
Transport-level failures derive from
[`HonuaTransportError`][honua_sdk.errors.HonuaTransportError], with
[`HonuaTimeoutError`][honua_sdk.errors.HonuaTimeoutError] for explicit
deadline misses. A gRPC call without a reply raises
[`HonuaGrpcTransportError`][honua_sdk.errors.HonuaGrpcTransportError] or
[`HonuaGrpcTimeoutError`][honua_sdk.errors.HonuaGrpcTimeoutError]; a write may have
been applied all the same. A paged read that cannot reach its last row raises
[`HonuaIncompleteResultError`][honua_sdk.errors.HonuaIncompleteResultError].
An edit with a value that is not a feature raises
[`HonuaInvalidFeatureError`][honua_sdk.errors.HonuaInvalidFeatureError] before a
request is sent. It is a
[`HonuaInvalidArgumentError`][honua_sdk.errors.HonuaInvalidArgumentError], which
names any other argument that the SDK cannot use, such as a bounding box of three
numbers, and is a ``ValueError`` too.

The text of an HTTP error includes what the server explained, such as the name
of an unknown field; ``error.details`` holds the same explanations as a tuple.
The text of a request timeout names the request path, the limit that passed and
the number of attempts, also available as ``error.request_path``,
``error.limit_seconds`` and ``error.attempts``. Credentials are masked in all of
them.

Catch ``HonuaError`` to handle any SDK failure; catch the narrower
subclasses when you want retry or surfacing logic tuned to a specific
failure mode. See
[Quickstart › Common errors](../../quickstart.md#common-errors) for
worked examples.

```python
# Fragment. Needs client: HonuaClient
from honua_sdk import HonuaRateLimitError, HonuaTimeoutError

try:
    result = client.query_features("svc", 0)
except HonuaRateLimitError as exc:
    retry_after = exc.retry_after
```

**See also**: [Quickstart › Common errors](../../quickstart.md#common-errors)
for retry recipes, and [Clients](clients.md) for how `timeout=` and
`with_options(timeout=...)` interact with `HonuaTimeoutError`.

::: honua_sdk.errors.HonuaError
::: honua_sdk.errors.HonuaHttpError
::: honua_sdk.errors.HonuaAuthError
::: honua_sdk.errors.HonuaRateLimitError
::: honua_sdk.errors.HonuaResponseError
::: honua_sdk.errors.HonuaTransportError
::: honua_sdk.errors.HonuaTimeoutError
::: honua_sdk.errors.HonuaGrpcError
::: honua_sdk.errors.HonuaGrpcTransportError
::: honua_sdk.errors.HonuaGrpcTimeoutError
::: honua_sdk.errors.HonuaIncompleteResultError
::: honua_sdk.errors.HonuaInvalidArgumentError
::: honua_sdk.errors.HonuaInvalidFeatureError
