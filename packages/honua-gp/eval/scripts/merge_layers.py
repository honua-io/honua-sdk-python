"""Merge a filtered feature layer with a second layer via overlay.merge."""

from eval._stub import bootstrap_eval_session

gp = bootstrap_eval_session()

gp.management.MakeFeatureLayer("honua://services/test_service/0", "active_lyr", "status = 'active'")
result = gp.management.Merge(["active_lyr", "honua://services/test_service/1"], "merged")
print(f"merge_layers ok output={result[0]}")
from eval._emit import emit_response, feature_layer_fingerprint
emit_response('merge_layers', feature_layer_fingerprint(result))
