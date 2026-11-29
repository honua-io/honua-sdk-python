"""Chain management.Copy and management.CalculateField via server processes."""

from eval._stub import bootstrap_eval_session

gp = bootstrap_eval_session()

gp.management.Copy("honua://services/test_service/1", "published_stage")
result = gp.management.CalculateField("honua://services/test_service/1", "reviewed", "1")
print(f"copy_then_calculate_field ok output={result[0]}")
from eval._emit import emit_response, feature_layer_fingerprint
emit_response('copy_then_calculate_field', feature_layer_fingerprint(result))
