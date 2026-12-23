"""Project a layer then buffer the projected output."""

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

gp.management.Project("honua://services/test_service/0", "parcels_wgs", 4326)
result = gp.analysis.Buffer("honua://services/test_service/0", "parcels_buf", "1 Kilometers", dissolve_option="ALL")
print(f"project_kilometers_buffer ok output={result[0]}")
from eval._emit import emit_response, feature_layer_fingerprint
emit_response('project_kilometers_buffer', feature_layer_fingerprint(result))
