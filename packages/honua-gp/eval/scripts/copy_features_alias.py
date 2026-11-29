"""CopyFeatures alias backed by data-management.copy-features."""

from eval._stub import bootstrap_eval_session

gp = bootstrap_eval_session()

result = gp.management.CopyFeatures("honua://services/test_service/1", "parcels_published")
print(f"copy_features_alias ok output={result[0]}")
from eval._emit import copy_features_fingerprint, emit_response
emit_response('copy_features_alias', copy_features_fingerprint(result))
