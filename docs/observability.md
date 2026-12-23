---
type: guide
title: "OpenTelemetry tracing and metrics"
description: "Configure optional zero-overhead OpenTelemetry spans, W3C trace context propagation, retry/failure-receipt attributes, and metrics across HTTP and gRPC clients."
tags: [observability, opentelemetry, tracing, metrics, grpc, http]
---
# OpenTelemetry Tracing and Metrics

`honua-sdk` ships optional, zero-overhead OpenTelemetry instrumentation across
both HTTP (`HonuaClient`, `AsyncHonuaClient`, `HonuaAdminClient`, and protocol
clients) and gRPC (`HonuaGrpcClient`, `HonuaGrpcAsyncClient`) transports.

When `opentelemetry-api` is not installed, or when no tracer/meter provider is
configured, instrumentation degrades to a no-op with zero required runtime
dependencies.

## Install the optional extra

```bash
pip install "honua-sdk[otel]"
```

Pair `opentelemetry-api` with `opentelemetry-sdk` (and your chosen exporter,
such as OTLP) in your application to export spans and metrics.

## Automatic discovery and explicit configuration

When `opentelemetry-api` is installed, `honua_sdk.telemetry` automatically
discovers the globally configured `TracerProvider`, `MeterProvider`, and W3C
propagator under the instrumentation scope `"Honua.Sdk"`.

You can also register explicit providers or disable instrumentation at runtime:

```python
# Fragment. Needs my_tracer: Any; my_meter: Any
from honua_sdk.telemetry import (
    TelemetryConfig,
    configure_telemetry,
    disable_telemetry,
    reset_telemetry,
)

# Register explicit tracer, meter, or propagator instances
configure_telemetry(TelemetryConfig(tracer=my_tracer, meter=my_meter))

# Disable instrumentation even if opentelemetry-api is installed
disable_telemetry()

# Restore automatic opentelemetry-api discovery
reset_telemetry()
```

## Emitted spans and W3C context propagation

Every outbound HTTP and gRPC call creates a `CLIENT` span and propagates W3C
`traceparent` and `tracestate` context headers/metadata without overwriting
caller-supplied values:

| Transport | Span name pattern | Core attributes |
|-----------|-------------------|-----------------|
| HTTP | `honua.<protocol> <METHOD>` | `honua.sdk.protocol`, `http.request.method`, `url.path`, `honua.sdk.status_code` |
| gRPC | `honua.grpc /geospatial.v1.FeatureService/<Method>` | `honua.sdk.protocol` (`"grpc"`), `rpc.system` (`"grpc"`), `rpc.service`, `rpc.method`, `rpc.grpc.status_code`, `honua.sdk.status_code` |

## Retry and failure-receipt attributes

Spans record structured retry metadata and Honua `TerminalFailureReceipt`
fields whenever retries or failures occur:

| Attribute | Meaning |
|-----------|---------|
| `honua.sdk.retry.count` | Number of retry attempts performed for the call (`0` on first-attempt completion) |
| `honua.sdk.retry.backoff_seconds` | Cumulative retry backoff delay in seconds |
| `honua.sdk.retry.reason` | Trigger for the most recent retry attempt |
| `error.type` | Failure classification (HTTP status code, gRPC status name, or exception class name) |
| `honua.failure.kind` | Canonical Honua `FailureKind` (`authentication`, `throttled`, `unavailable`, `validation`, ...) |
| `honua.failure.code` | Machine-readable error code from the server or default failure class |
| `honua.failure.retryable` | Boolean indicating whether the terminal failure is retryable |
| `honua.failure.correlation_id` | Server correlation or request identifier when present |
| `honua.failure.retry_after_seconds` | Parsed `Retry-After` delay in seconds when present |

Each retry attempt also appends a `honua.sdk.retry` span event when supported
by the active span implementation.

## Metrics

When a `MeterProvider` is active under meter `"Honua.Sdk"`, the SDK records:

| Metric | Instrument | Unit | Attributes |
|--------|------------|------|------------|
| `honua.client.requests` | Counter | `{request}` | `honua.sdk.protocol`, `honua.sdk.status_code` |
| `honua.client.request.duration` | Histogram | `s` | `honua.sdk.protocol`, `honua.sdk.status_code` |
| `honua.client.request.errors` | Counter | `{error}` | `honua.sdk.protocol`, `honua.sdk.status_code`, `error.type` |
| `honua.client.request.retries` | Counter | `{retry}` | `honua.sdk.protocol`, `honua.sdk.status_code`, `honua.sdk.retry.reason` |
