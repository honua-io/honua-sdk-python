"""Copy a server layer to a new persisted layer via data-management.copy-features."""

from eval._stub import bootstrap_eval_session

gp = bootstrap_eval_session()

result = gp.management.Copy("honua://services/test_service/1", "pavement_backup")
print(f"copy_pavement_to_backup ok output={result[0]}")
from eval._emit import copy_features_fingerprint, emit_response
emit_response('copy_pavement_to_backup', copy_features_fingerprint(result))
