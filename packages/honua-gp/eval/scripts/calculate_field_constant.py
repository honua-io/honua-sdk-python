"""Calculate a constant field value via transform.computed-field."""

from eval._stub import bootstrap_eval_session

gp = bootstrap_eval_session()

result = gp.management.CalculateField("honua://services/test_service/0", "active", "1", where_clause="status = 'active'")
print(f"calculate_field_constant ok output={result[0]}")
from eval._emit import emit_response, feature_layer_fingerprint
emit_response('calculate_field_constant', feature_layer_fingerprint(result))
