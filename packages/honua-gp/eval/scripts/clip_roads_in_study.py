"""Clip features against a study-area layer via overlay.clip."""

from eval._stub import bootstrap_eval_session

gp = bootstrap_eval_session()

result = gp.analysis.Clip("honua://services/test_service/0", "honua://services/test_service/1", "roads_clip")
print(f"clip_roads_in_study ok output={result[0]}")
from eval._emit import emit_response, feature_layer_fingerprint
emit_response('clip_roads_in_study', feature_layer_fingerprint(result))
