"""Union two layers via overlay.union."""

from eval._stub import bootstrap_eval_session

gp = bootstrap_eval_session()

result = gp.analysis.Union(["honua://services/test_service/0", "honua://services/test_service/1"], "zoning_union", "ALL")
print(f"union_zoning_layers ok output={result[0]}")
from eval._emit import emit_response, feature_layer_fingerprint
emit_response('union_zoning_layers', feature_layer_fingerprint(result))
