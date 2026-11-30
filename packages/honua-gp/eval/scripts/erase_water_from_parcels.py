"""Erase features covered by an erase layer via overlay.erase."""

from eval._stub import bootstrap_eval_session

gp = bootstrap_eval_session()

result = gp.analysis.Erase("honua://services/test_service/0", "honua://services/test_service/1", "parcels_dry")
print(f"erase_water_from_parcels ok output={result[0]}")
from eval._emit import emit_response, feature_layer_fingerprint
emit_response('erase_water_from_parcels', feature_layer_fingerprint(result))
