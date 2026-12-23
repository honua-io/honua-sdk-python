"""Buffer via the Buffer_analysis legacy suffix alias."""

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

result = gp.Buffer_analysis("honua://services/test_service/0", "trails_buffer", "15 Meters", dissolve_option="ALL")
print(f"buffer_legacy_suffix ok output={result[0]}")
from eval._emit import emit_response, feature_layer_fingerprint
emit_response('buffer_legacy_suffix', feature_layer_fingerprint(result))
