"""``honua`` command-line interface.

A thin, dependency-free (stdlib :mod:`argparse`) CLI that mirrors the core
browse/list/style surface of the JS ``@honua/sdk-js`` CLI on top of the
existing :class:`honua_sdk.HonuaClient`. It deliberately stays inside what the
data-plane client already supports and invents no server features.

Commands
--------
``honua services``
    Browse the GeoServices catalog (service / dataset browse). Mirrors the JS
    CLI service-explorer surface via :meth:`HonuaClient.list_service_summaries`.

``honua layers SERVICE_ID``
    List the layers and tables (sources) advertised by a FeatureServer's
    metadata document. Mirrors the JS layer / source listing via
    :meth:`HonuaClient.feature_server`.

``honua style apply SERVICE_ID``
    Render a MapServer ``export`` image applying a named renderer/style. This
    is the closest capability the data-plane client exposes to the JS CLI's
    ``style apply``; the bytes are written to ``--out`` (or stdout). It relies
    on :meth:`HonuaClient.export_map`.

``honua query SERVICE_ID LAYER_ID``
    Query one FeatureServer layer (``--where``, ``--out-fields``,
    ``--order-by``, ``--limit``, ``--offset``) and print the server's GeoJSON
    (default) or GeoServices JSON page, or only the matching count with ``--count``.
    It relies on :meth:`HonuaClient.query_features`. One request is made; a
    page cut short by the server carries ``exceededTransferLimit``.

``honua doctor``
    Emit or read-only replay a canonical, sanitized diagnostic bundle for local
    support review. It never uploads or persists raw HTTP traffic.

``honua gp inspect|logs``
    Read one ``honua.job-diagnostics/v1`` projection. A local receipt directory
    is formatted offline. A remote job id uses the configured endpoint and
    current credentials. These commands do not require the devkit.

``honua gp``
    Invoke the separately installed ``honua-gp-devkit`` developer tool for
    every other GP command. This explicit local CLI path does not change
    server SDK submission or routing.

``honua datasource | layer | proposal``
    The operator workflow from ``honua-admin`` (``pip install honua-admin``):
    create and test Connections, publish, enable and disable Layers, and read,
    approve or reject operation proposals. The same commands ship as the
    ``honua-admin`` console script; see :mod:`honua_admin.cli`.

``honua admin | map | login | ...``
    Commands only the ``@honua/sdk-js`` CLI implements (``JS_CLI_COMMANDS``)
    forward to that CLI when an installed ``@honua/sdk-js`` package's ``honua``
    launcher is on ``PATH``, or when ``HONUA_JS_CLI`` names its ``bin.js``.
    Any other unknown command exits ``2`` without running another program.

A server or transport refusal exits ``1`` with ``error: HTTP <status>: ...``
on stderr; a usage error exits ``2``.

The base URL is read from ``--base-url`` or the ``HONUA_BASE_URL`` environment
variable; an optional API key from ``--api-key`` or ``HONUA_API_KEY``.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib
import json
import os
import platform
import re
import shutil
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import __version__
from ._source_verify import normalize_bbox_argv, parse_bbox_arg
from .client import HonuaClient
from .diagnostics import (
    DIAGNOSTIC_SCHEMA_SHA256,
    DIAGNOSTIC_SCHEMA_URL,
    DiagnosticError,
    assert_diagnostic_bundle,
    create_diagnostic_bundle,
    probe_capabilities,
    replay_diagnostic_bundle,
)
from .errors import HonuaError, HonuaInvalidArgumentError
from .gp_diagnostics import run_gp_diagnostics_command

if TYPE_CHECKING:
    from .models import ServiceSummary

_ENV_BASE_URL = "HONUA_BASE_URL"
_ENV_API_KEY = "HONUA_API_KEY"
_MAX_DIAGNOSTIC_INPUT_BYTES = 30 * 1024 * 1024


class _DoctorCliError(ValueError):
    """Safe command error whose message contains no captured input."""


def _resolve_base_url(args: argparse.Namespace) -> str:
    base_url = args.base_url or os.environ.get(_ENV_BASE_URL)
    if not base_url:
        raise SystemExit(
            f"error: a base URL is required (pass --base-url or set {_ENV_BASE_URL})",
        )
    return base_url


def _resolve_api_key(args: argparse.Namespace) -> str | None:
    return args.api_key or os.environ.get(_ENV_API_KEY)


def _make_client(args: argparse.Namespace) -> HonuaClient:
    try:
        return HonuaClient(_resolve_base_url(args), api_key=_resolve_api_key(args))
    except ValueError as exc:
        # Configuration refusals (e.g. credentials over non-loopback http://).
        raise SystemExit(f"error: {exc}") from exc


def _emit_json(payload: Any, out: Any) -> None:
    json.dump(payload, out, indent=2, default=str)
    out.write("\n")


def _service_rows(summaries: Sequence[ServiceSummary]) -> list[dict[str, Any]]:
    return [{"name": s.name, "type": s.type, "url": s.url} for s in summaries]


def _print_table(rows: Sequence[dict[str, Any]], columns: Sequence[str], out: Any) -> None:
    if not rows:
        out.write("(no entries)\n")
        return
    widths = {col: len(col) for col in columns}
    for row in rows:
        for col in columns:
            widths[col] = max(widths[col], len(str(row.get(col, "") or "")))
    header = "  ".join(col.ljust(widths[col]) for col in columns)
    out.write(header.rstrip() + "\n")
    out.write("  ".join("-" * widths[col] for col in columns) + "\n")
    for row in rows:
        out.write("  ".join(str(row.get(col, "") or "").ljust(widths[col]) for col in columns).rstrip() + "\n")


def _layer_rows(metadata: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for kind in ("layers", "tables"):
        for entry in metadata.get(kind) or []:
            if not isinstance(entry, dict):
                continue
            rows.append(
                {
                    "id": entry.get("id"),
                    "name": entry.get("name"),
                    "type": entry.get("type") or ("Table" if kind == "tables" else None),
                    "geometryType": entry.get("geometryType"),
                }
            )
    return rows


def _cmd_services(args: argparse.Namespace, out: Any) -> int:
    with _make_client(args) as client:
        summaries = client.list_service_summaries()
    rows = _service_rows(summaries)
    if args.format == "table":
        _print_table(rows, ["name", "type", "url"], out)
    else:
        _emit_json(rows, out)
    return 0


def _cmd_layers(args: argparse.Namespace, out: Any) -> int:
    with _make_client(args) as client:
        metadata = client.feature_server(args.service_id).metadata()
    rows = _layer_rows(metadata)
    if args.format == "table":
        _print_table(rows, ["id", "name", "type", "geometryType"], out)
    else:
        _emit_json(rows, out)
    return 0


def _cmd_query(args: argparse.Namespace, out: Any) -> int:
    extra_params: dict[str, Any] = {}
    if args.bbox is not None:
        extra_params["geometry"] = parse_bbox_arg(str(args.bbox))
        extra_params["geometryType"] = "esriGeometryEnvelope"
        extra_params["inSR"] = 4326
        extra_params["spatialRel"] = "esriSpatialRelIntersects"
    if args.count:
        extra_params["returnCountOnly"] = "true"
    else:
        extra_params["f"] = args.format
        if args.order_by is not None:
            extra_params["orderByFields"] = args.order_by
        if args.limit is not None:
            extra_params["resultRecordCount"] = args.limit
        if args.offset is not None:
            extra_params["resultOffset"] = args.offset
    with _make_client(args) as client:
        document = client.query_features(
            args.service_id,
            args.layer_id,
            where=args.where,
            out_fields=args.out_fields,
            return_geometry=not args.count,
            extra_params=extra_params,
        )
    if args.count:
        count = document.get("count")
        if args.json:
            _emit_json({"count": count}, out)
        else:
            out.write(f"{count}\n")
    else:
        _emit_json(document, out)
    return 0


def _cmd_style_apply(args: argparse.Namespace, out: Any) -> int:
    extra_params: dict[str, Any] = {}
    if args.style is not None:
        # MapServer/dynamicLayers carry the named renderer; forward it verbatim
        # so the server applies the style during rendering.
        extra_params["style"] = args.style
    if args.layers is not None:
        extra_params["layers"] = args.layers
    with _make_client(args) as client:
        image = client.export_map(
            args.service_id,
            args.bbox,
            image_format=args.image_format,
            extra_params=extra_params or None,
        )
    if args.out is None or args.out == "-":
        sys.stdout.buffer.write(image)
    else:
        with open(args.out, "wb") as handle:
            handle.write(image)
        out.write(f"wrote {len(image)} bytes to {args.out}\n")
    return 0


def _cmd_doctor(args: argparse.Namespace, out: Any) -> int:
    if args.replay:
        if args.exchange:
            raise _DoctorCliError("doctor accepts either --replay or --exchange, not both")
        base_url = args.base_url or os.environ.get(_ENV_BASE_URL)
        if not base_url:
            raise _DoctorCliError("doctor replay requires --base-url or HONUA_BASE_URL")
        source_bundle = _read_diagnostic_json(args.replay)
        assert_diagnostic_bundle(source_bundle)
        replayed = replay_diagnostic_bundle(source_bundle, base_url, timeout=args.timeout)
        _write_diagnostic_bundle_safe(args.output, replayed)
        _emit_doctor_result(out, replayed, outcome="replayed", capability_probe="not-applicable")
        return 0

    if args.classification is None or args.redaction_acknowledged is None or args.share_with_support is None:
        raise _DoctorCliError("doctor emission requires classification and both explicit consent values")
    exchanges: list[dict[str, Any]] = []
    base_url = args.base_url or os.environ.get(_ENV_BASE_URL)
    if base_url:
        exchanges.append(probe_capabilities(base_url, timeout=args.timeout))
    if args.exchange:
        exchanges.append(_captured_exchange(_read_diagnostic_json(args.exchange)))
    if not exchanges:
        raise _DoctorCliError("doctor requires --base-url/HONUA_BASE_URL or --exchange")

    bundle = create_diagnostic_bundle(
        content_classification=args.classification,
        redaction_acknowledged=_explicit_bool(args.redaction_acknowledged),
        share_with_support=_explicit_bool(args.share_with_support),
        exchanges=exchanges,
        bundle_id=args.bundle_id,
        granted_by=args.granted_by,
    )
    _write_diagnostic_bundle_safe(args.output, bundle)
    _emit_doctor_result(
        out,
        bundle,
        outcome="emitted",
        capability_probe="attempted" if base_url else "not-configured",
    )
    return 0


def _emit_doctor_result(
    out: Any,
    bundle: Mapping[str, Any],
    *,
    outcome: str,
    capability_probe: str,
) -> None:
    result = {
        "format": "honua.doctor-result.v1",
        "outcome": outcome,
        "outputWritten": True,
        "envelopeCount": len(bundle["envelopes"]),
        "capabilityProbe": capability_probe,
        "runtime": {"python": platform.python_version(), "platform": sys.platform},
        "sdk": {"package": "honua-sdk", "version": __version__},
        "schema": DIAGNOSTIC_SCHEMA_URL,
        "schemaSha256": DIAGNOSTIC_SCHEMA_SHA256,
        "uploaded": False,
    }
    _emit_json(result, out)


def _read_diagnostic_json(path: str) -> object:
    try:
        source = Path(path)
        size = source.stat().st_size
        if not source.is_file() or size > _MAX_DIAGNOSTIC_INPUT_BYTES:
            raise _DoctorCliError("diagnostic input is not a regular file or exceeds 30 MiB")
        with source.open(encoding="utf-8") as handle:
            return json.load(handle)
    except _DoctorCliError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise _DoctorCliError("diagnostic input could not be read as JSON") from exc


def _captured_exchange(value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _DoctorCliError("captured exchange must be a JSON object")
    request = value.get("request")
    response = value.get("response")
    if not isinstance(request, dict):
        raise _DoctorCliError("captured exchange requires a request object")
    method = request.get("method")
    url = request.get("url")
    if not isinstance(method, str) or not isinstance(url, str):
        raise _DoctorCliError("captured exchange requires request.method and request.url strings")
    exchange: dict[str, Any] = {"method": method, "url": url}
    if "headers" in request:
        exchange["requestHeaders"] = request["headers"]
    if "body" in request:
        exchange["requestBody"] = request["body"]
    if response is not None:
        _copy_captured_response(response, exchange)
    for name in ("correlationId", "traceId", "capturedAt"):
        if name in value:
            exchange[name] = value[name]
    return exchange


def _copy_captured_response(value: object, exchange: dict[str, Any]) -> None:
    if not isinstance(value, dict):
        raise _DoctorCliError("captured response must be a JSON object")
    status = value.get("statusCode", value.get("status"))
    if status is not None:
        exchange["statusCode"] = status
    for source_name, target_name in (
        ("mediaType", "mediaType"),
        ("headers", "responseHeaders"),
        ("body", "responseBody"),
    ):
        if source_name in value:
            exchange[target_name] = value[source_name]


def _write_diagnostic_bundle(path: str, bundle: object) -> None:
    assert_diagnostic_bundle(bundle)
    serialized = json.dumps(bundle, indent=2, sort_keys=True) + "\n"
    assert_diagnostic_bundle(json.loads(serialized))
    destination = Path(path).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{destination.name}.", dir=destination.parent, text=True)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            with contextlib.suppress(AttributeError, OSError):
                os.fchmod(handle.fileno(), 0o600)
            handle.write(serialized)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, destination)
        with contextlib.suppress(OSError):
            destination.chmod(0o600)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary)


def _write_diagnostic_bundle_safe(path: str, bundle: object) -> None:
    try:
        _write_diagnostic_bundle(path, bundle)
    except OSError as exc:
        raise _DoctorCliError("diagnostic output could not be written safely") from exc


def _explicit_bool(value: str) -> bool:
    if value not in {"true", "false"}:
        raise _DoctorCliError("doctor consent values must be explicitly true or false")
    return value == "true"


def _add_common_connection_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--base-url",
        default=None,
        help=f"Honua server base URL (or set {_ENV_BASE_URL}).",
    )
    parser.add_argument(
        "--api-key",
        default=None,
        help=f"API key for authentication (or set {_ENV_API_KEY}).",
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the ``honua`` argument parser."""
    parser = argparse.ArgumentParser(
        prog="honua",
        description="Command-line interface for the Honua geospatial platform.",
    )
    parser.add_argument("--version", action="version", version=f"honua {__version__}")
    subparsers = parser.add_subparsers(dest="command", metavar="<command>")
    subparsers.add_parser(
        "gp",
        help="Inspect job diagnostics, or run the separately installed local GP devkit.",
    )

    # honua services
    services = subparsers.add_parser(
        "services",
        help="List services in the GeoServices catalog (service/dataset browse).",
    )
    _add_common_connection_args(services)
    services.add_argument("--format", choices=("json", "table"), default="json")
    services.add_argument("--json", dest="format", action="store_const", const="json", help="Same as --format json.")
    services.set_defaults(func=_cmd_services)

    # honua layers SERVICE_ID
    layers = subparsers.add_parser(
        "layers",
        help="List a FeatureServer's layers and tables (layer/source list).",
    )
    _add_common_connection_args(layers)
    layers.add_argument("service_id", help="Catalog service identifier.")
    layers.add_argument("--format", choices=("json", "table"), default="json")
    layers.add_argument("--json", dest="format", action="store_const", const="json", help="Same as --format json.")
    layers.set_defaults(func=_cmd_layers)

    _add_query_parser(subparsers)

    # honua style apply SERVICE_ID
    style = subparsers.add_parser("style", help="Style operations.")
    style_sub = style.add_subparsers(dest="style_command", metavar="<subcommand>")
    style_apply = style_sub.add_parser(
        "apply",
        help="Render a map applying a named style (MapServer export).",
    )
    _add_common_connection_args(style_apply)
    style_apply.add_argument("service_id", help="Catalog service identifier.")
    style_apply.add_argument(
        "--bbox",
        required=True,
        help="Bounding box 'xmin,ymin,xmax,ymax'.",
    )
    style_apply.add_argument(
        "--style",
        default=None,
        help="Named style / renderer to apply during rendering.",
    )
    style_apply.add_argument(
        "--layers",
        default=None,
        help="Optional layers selector forwarded to the export request.",
    )
    style_apply.add_argument("--image-format", default="png", help="Output image format (default: png).")
    style_apply.add_argument(
        "--out",
        default=None,
        help="Output file path for the rendered image ('-' or omit for stdout).",
    )
    style_apply.set_defaults(func=_cmd_style_apply)
    style.set_defaults(func=_dispatch_style)

    # honua doctor
    doctor = subparsers.add_parser(
        "doctor",
        help="Write a local sanitized diagnostic-bundle.v1 support artifact.",
        description="Write a local sanitized diagnostic-bundle.v1 support artifact; the command never uploads.",
    )
    doctor.add_argument("--base-url", default=None, help=f"Anonymous capability probe URL (or {_ENV_BASE_URL}).")
    doctor.add_argument("--exchange", default=None, help="Captured failing exchange JSON read only in memory.")
    doctor.add_argument("--replay", default=None, help="Validated bundle to replay as one anonymous GET/HEAD.")
    doctor.add_argument(
        "--classification",
        required=False,
        choices=("unknown", "public", "internal", "customer-data", "secret-suspected"),
    )
    doctor.add_argument("--redaction-acknowledged", required=False, choices=("true", "false"))
    doctor.add_argument("--share-with-support", required=False, choices=("true", "false"))
    doctor.add_argument("--granted-by", default=None)
    doctor.add_argument("--bundle-id", default=None)
    doctor.add_argument("--timeout", type=float, default=10.0)
    doctor.add_argument("--output", required=True, help="Destination JSON file. The command never uploads.")
    doctor.set_defaults(func=_cmd_doctor)

    _add_operator_commands(subparsers)
    return parser


def _add_query_parser(subparsers: Any) -> None:
    """``honua query SERVICE_ID LAYER_ID``."""
    query = subparsers.add_parser(
        "query",
        help="Query a FeatureServer layer's features, or count them.",
        description="Query one FeatureServer layer. Prints the server's GeoJSON (default) or GeoServices JSON page.",
    )
    _add_common_connection_args(query)
    query.add_argument("service_id", help="Catalog service identifier.")
    query.add_argument("layer_id", type=int, help="Numeric layer index within the FeatureServer.")
    query.add_argument("--where", default="1=1", help="GeoServices WHERE clause (default: 1=1).")
    query.add_argument("--out-fields", default="*", help="Comma-separated fields to return (default: *).")
    query.add_argument("--order-by", default=None, help="orderByFields, e.g. 'name ASC'.")
    query.add_argument(
        "--bbox",
        default=None,
        help="Optional WGS 84 bounding box 'MINX,MINY,MAXX,MAXY'.",
    )
    query.add_argument("--limit", type=int, default=None, help="Maximum features in the page (resultRecordCount).")
    query.add_argument("--offset", type=int, default=None, help="Features to skip (resultOffset).")
    query.add_argument("--format", choices=("geojson", "json"), default="geojson", help="Response format.")
    query.add_argument("--count", action="store_true", help="Print only the number of matching features.")
    query.add_argument("--json", action="store_true", help='With --count, print {"count": N}.')
    query.set_defaults(func=_cmd_query)


def _add_operator_commands(subparsers: Any) -> None:
    """Mount ``honua-admin``'s datasource/layer/proposal groups, or a pointer to install it."""
    try:
        admin_cli = importlib.import_module("honua_admin.cli")
    except ImportError:
        admin_cli = None
    if admin_cli is not None and hasattr(admin_cli, "add_operator_commands"):
        admin_cli.add_operator_commands(subparsers)
        return
    for name in ("datasource", "layer", "proposal"):
        stub = subparsers.add_parser(name, help=f"{name} commands (requires honua-admin).", add_help=False)
        stub.add_argument("rest", nargs=argparse.REMAINDER)
        stub.set_defaults(func=_missing_admin)


def _missing_admin(args: argparse.Namespace, out: Any) -> int:
    sys.stderr.write(
        f"error: `honua {args.command}` needs the control-plane package: pip install 'honua-admin>=0.1.10'\n"
    )
    return 2


def _dispatch_style(args: argparse.Namespace, out: Any) -> int:
    # ``honua style`` with no subcommand: show help for the style group.
    out.write("error: 'style' requires a subcommand (apply)\n")
    return 2


# Commands implemented only by the ``@honua/sdk-js`` CLI (its ``COMMANDS``
# table in ``src/cli/main.ts``, minus the commands this parser implements).
# Only these are forwarded; every other unrecognised command is a usage error.
JS_CLI_COMMANDS: frozenset[str] = frozenset(
    {
        "admin",
        "connection",
        "explain",
        "geocode",
        "import",
        "login",
        "logout",
        "map",
        "stac",
        "studio",
        "tiles",
        "whoami",
    }
)

_ENV_JS_CLI = "HONUA_JS_CLI"
_JS_PACKAGE_NAME = "@honua/sdk-js"
_JS_BIN_DEPTH = 3  # <package>/dist/src/cli/bin.js
_JS_LAUNCHER_NAMES = ("honua", "honua.cmd", "honua.ps1")
_JS_LAUNCHER_MAX_BYTES = 8192
# npm/cmd-shim launchers name the package entry point relative to their own
# directory: ``"%dp0%\node_modules\@honua\sdk-js\dist\src\cli\bin.js"``
# (.cmd) or ``"$basedir/node_modules/@honua/sdk-js/dist/src/cli/bin.js"``
# (.ps1 / sh).
_JS_LAUNCHER_TARGET = re.compile(r"(?:%~?dp0%?|\$basedir)[\\/]+([^\"'\s%$]+?[\\/]bin\.js)")


def _declared_honua_bin(package_root: Path) -> Path | None:
    """Return the ``honua`` bin declared by an ``@honua/sdk-js`` ``package.json``, if any."""
    try:
        manifest = json.loads((package_root / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(manifest, dict) or manifest.get("name") != _JS_PACKAGE_NAME:
        return None
    bins = manifest.get("bin")
    declared = bins.get("honua") if isinstance(bins, dict) else None
    return package_root / declared if isinstance(declared, str) else None


def _is_honua_js_bin(path: Path) -> bool:
    """Return whether *path* is the ``honua`` entry point of an ``@honua/sdk-js`` install.

    The positive identity check: the file is ``dist/src/cli/bin.js`` inside a
    package whose ``package.json`` is named ``@honua/sdk-js`` and declares this
    file as its ``honua`` bin. Any other file is not forwarded to.
    """
    try:
        resolved = path.resolve(strict=True)
        if resolved.name != "bin.js" or not resolved.is_file() or len(resolved.parents) <= _JS_BIN_DEPTH:
            return False
        declared = _declared_honua_bin(resolved.parents[_JS_BIN_DEPTH])
        return declared is not None and declared.resolve(strict=True) == resolved
    except (OSError, RuntimeError):
        return False


def _js_bin_from_launcher(launcher: Path) -> Path | None:
    """Return the verified ``@honua/sdk-js`` ``bin.js`` behind a ``honua`` launcher on ``PATH``.

    Handles the npm layouts: a symlink to ``bin.js`` (POSIX global and local
    installs) and the ``honua`` / ``honua.cmd`` / ``honua.ps1`` text shims
    that npm writes on Windows. Returns ``None`` for anything else, including
    this Python console script.
    """
    if _is_honua_js_bin(launcher):
        return launcher.resolve()
    try:
        with launcher.open("rb") as handle:
            head = handle.read(_JS_LAUNCHER_MAX_BYTES).decode("utf-8", errors="ignore")
    except OSError:
        return None
    for match in _JS_LAUNCHER_TARGET.finditer(head):
        candidate = launcher.parent / match.group(1).replace("\\", "/")
        if _is_honua_js_bin(candidate):
            return candidate.resolve()
    return None


def _control_plane_cli() -> Path | None:
    """Locate the ``@honua/sdk-js`` CLI that owns :data:`JS_CLI_COMMANDS`.

    ``HONUA_JS_CLI`` is an explicit override and is used as given (for example
    a ``bin.js`` in a local ``honua-sdk-js`` checkout). Otherwise each ``honua``
    launcher on ``PATH`` is checked, and only one that resolves to the
    ``bin.js`` of an installed ``@honua/sdk-js`` package is used.
    """
    override = os.environ.get(_ENV_JS_CLI, "").strip()
    if override:
        candidate = Path(override)
        return candidate if candidate.is_file() else None
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        if not directory:
            continue
        launchers: list[Path] = []
        found = shutil.which("honua", path=directory)
        if found is not None:
            launchers.append(Path(found))
        # Check every npm launcher name directly as well: on Windows
        # shutil.which ignores the extensionless ``honua`` (sh shim or symlink).
        for name in _JS_LAUNCHER_NAMES:
            launcher = Path(directory) / name
            if launcher.is_file() and launcher not in launchers:
                launchers.append(launcher)
        for launcher in launchers:
            binary = _js_bin_from_launcher(launcher)
            if binary is not None:
                return binary
    return None


def _delegate_control_plane(argv: Sequence[str], runner: Any = None) -> int:
    """Forward a :data:`JS_CLI_COMMANDS` command to the JavaScript CLI."""
    binary = _control_plane_cli()
    if binary is None:
        # Name the command from the constant set, never echo raw argv.
        command_name = next((name for name in sorted(JS_CLI_COMMANDS) if argv and name == argv[0]), "admin")
        sys.stderr.write(
            f"error: `honua {command_name}` is provided by the legacy @honua/sdk-js (0.x) CLI, which was not found "
            "(note: @honua/sdk 1.x ships only `honua-skills`, not the `honua` CLI). "
            "Install the legacy CLI with `npm install -g @honua/sdk-js`, or set HONUA_JS_CLI to its bin.js. "
            "The Python operator commands are `honua datasource|layer|proposal` "
            "(or the `honua-admin` script from honua-admin).\n"
        )
        return 127
    command = [str(binary), *argv]
    if binary.suffix == ".js":
        node = shutil.which("node")
        if node is None:
            sys.stderr.write("error: node is required to launch the JavaScript honua CLI\n")
            return 127
        command = [node, *command]
    if runner is not None:
        return int(runner(command))
    try:
        os.execv(command[0], command)  # noqa: S606 — deliberate process replacement for the console entry point
    except OSError as exc:
        sys.stderr.write(f"error: could not launch the JavaScript honua CLI: {exc.strerror}\n")
        return 127
    return 127  # pragma: no cover — execv does not return


def _parser_commands(parser: argparse.ArgumentParser) -> frozenset[str]:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return frozenset(action.choices)
    return frozenset()  # pragma: no cover — build_parser always adds subcommands


def _unknown_command(parser: argparse.ArgumentParser) -> int:
    # The unrecognised token is not echoed: a misplaced argument can be a secret.
    known = ", ".join(sorted(_parser_commands(parser)))
    forwarded = ", ".join(sorted(JS_CLI_COMMANDS))
    sys.stderr.write(
        "error: unknown command.\n"
        f"Commands: {known}.\n"
        f"Forwarded to the @honua/sdk-js CLI: {forwarded}.\n"
        "Run `honua --help` for usage.\n"
    )
    return 2


def _delegate_gp(argv: Sequence[str], runner: Any = None) -> int:
    """Launch the explicit developer tool without a shell or server fallback."""
    executable = os.environ.get("HONUA_GP_CLI", "").strip() or "honua-gp-devkit"
    binary = shutil.which(executable)
    if binary is None:
        sys.stderr.write(
            "error: honua gp requires the separately installed Honua.Geoprocessing.Cli devkit. "
            "Put honua-gp-devkit on PATH or set HONUA_GP_CLI to its executable path. "
            "See https://docs.honua.io/guides/query-analyze/gp-devkit-authoring\n"
        )
        return 127
    command = [binary, *argv]
    if runner is not None:
        return int(runner(command))
    try:
        os.execv(binary, command)  # noqa: S606 — explicit trusted developer CLI, no shell
    except OSError as exc:
        sys.stderr.write(f"error: could not launch the GP devkit: {exc.strerror}\n")
        return 127
    return 127  # pragma: no cover — execv does not return


def _dispatch_gp(argv: Sequence[str]) -> int:
    """Read job diagnostics here; forward every other ``honua gp`` command."""
    if list(argv[:1]) in (["inspect"], ["logs"]):
        return run_gp_diagnostics_command(argv, client_factory=_make_client)
    return _delegate_gp(argv)


def _route_outside_parser(forwarded: Sequence[str], parser: argparse.ArgumentParser) -> int | None:
    """Handle ``gp``, JavaScript CLI commands and unknown commands; ``None`` means parse here."""
    head = forwarded[0] if forwarded else ""
    if head == "gp":
        return _dispatch_gp(forwarded[1:])
    if head in JS_CLI_COMMANDS:
        return _delegate_control_plane(forwarded)
    if head and not head.startswith("-") and head not in _parser_commands(parser):
        return _unknown_command(parser)
    return None


def _run(command: Callable[[argparse.Namespace, Any], int], args: argparse.Namespace) -> int:
    """Run a parsed command; refusals exit ``1`` and unusable arguments exit ``2``."""
    try:
        return int(command(args, sys.stdout))
    except (DiagnosticError, _DoctorCliError):
        sys.stderr.write("error: doctor refused unsafe or invalid diagnostic input\n")
        return 1
    except HonuaInvalidArgumentError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    except (HonuaError, OSError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 1
    except ValueError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for the ``honua`` console script.

    Commands only the ``@honua/sdk-js`` CLI implements (:data:`JS_CLI_COMMANDS`,
    such as ``honua admin`` and ``honua map``) are forwarded to that program
    when it is installed or named by ``HONUA_JS_CLI``. Every other command is
    handled by this data-plane parser; an unknown command is a usage error and
    is never forwarded.
    """
    forwarded = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    routed = _route_outside_parser(forwarded, parser)
    if routed is not None:
        return routed
    args = parser.parse_args(normalize_bbox_argv(forwarded))
    func = getattr(args, "func", None)
    if func is None:
        parser.print_help()
        return 2
    return _run(func, args)


__all__ = [
    "JS_CLI_COMMANDS",
    "build_parser",
    "main",
]


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
