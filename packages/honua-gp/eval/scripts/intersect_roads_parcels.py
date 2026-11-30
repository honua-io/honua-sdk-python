"""Intersect two layers via overlay.intersect."""

from eval._stub import bootstrap_eval_session

gp = bootstrap_eval_session()

result = gp.analysis.Intersect(["honua://services/test_service/0", "honua://services/test_service/1"], "roads_x_parcels", "ALL")
print(f"intersect_roads_parcels ok output={result[0]}")
from eval._emit import emit_response, feature_layer_fingerprint
emit_response('intersect_roads_parcels', feature_layer_fingerprint(result))
