"""Buffer then Dissolve, both via the layer-aware projection."""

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

gp.analysis.Buffer("honua://services/test_service/0", "roads_buffer", "5 Meters", dissolve_option="ALL")
result = gp.management.Dissolve("honua://services/test_service/0", "roads_dissolved", dissolve_field=["status"])
print(f"buffer_then_dissolve ok output={result[0]}")
from eval._emit import emit_response, feature_layer_fingerprint
emit_response('buffer_then_dissolve', feature_layer_fingerprint(result))
