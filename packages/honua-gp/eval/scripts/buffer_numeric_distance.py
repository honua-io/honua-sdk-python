"""Buffer a layer in degrees: a bare number asks for a unit, then the unit is written."""

import sys
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[2]
for path in (PACKAGE_ROOT, PACKAGE_ROOT.parent.parent / "packages" / "honua-sdk", PACKAGE_ROOT.parent.parent / "packages" / "honua-admin"):
    candidate = str(path)
    if candidate not in sys.path:
        sys.path.insert(0, candidate)

from eval._stub import install_stub, stub_active

import honua_gp as gp

if stub_active():
    install_stub()
else:
    # Live mode: pick up HONUA_BASE_URL / HONUA_API_KEY / HONUA_BEARER_TOKEN
    # so the script runs against the configured Honua deployment.
    gp.configure_from_env()

gp.env.workspace = "honua://services/transport"
gp.env.overwriteOutput = True

try:
    gp.analysis.Buffer("honua://services/test_service/0", "roads_buf_num", 50, dissolve_option="ALL")
except gp.HonuaGpConfigurationError as exc:
    print(f"unit needed: {exc}")
else:
    raise SystemExit("a bare number was accepted on a layer in degrees")
result = gp.analysis.Buffer("honua://services/test_service/0", "roads_buf_num", "50 Meters", dissolve_option="ALL")
print(f"buffer_numeric_distance ok output={result[0]}")
from eval._emit import emit_response, feature_layer_fingerprint
emit_response('buffer_numeric_distance', feature_layer_fingerprint(result))
