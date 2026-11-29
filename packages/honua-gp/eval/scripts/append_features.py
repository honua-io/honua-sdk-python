"""Append source features into a target schema with field mapping via data-management.append."""

from eval._stub import bootstrap_eval_session

gp = bootstrap_eval_session()

gp.management.MakeFeatureLayer("honua://services/test_service/0", "active_lyr", "status = 'active'")
result = gp.management.Append(["honua://services/test_service/1"], "active_lyr", "NO_TEST", field_mapping={"zone": "name"})
print(f"append_features ok output={result[0]}")
from eval._emit import emit_response, feature_layer_fingerprint
emit_response('append_features', feature_layer_fingerprint(result))
