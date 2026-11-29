"""Compute nearest feature distance and id via proximity.near."""

from eval._stub import bootstrap_eval_session

gp = bootstrap_eval_session()

result = gp.analysis.Near("honua://services/test_service/1", "honua://services/test_service/0")
print(f"near_features ok output={result[0]}")
from eval._emit import emit_response, feature_layer_fingerprint
emit_response('near_features', feature_layer_fingerprint(result))
