"""Chained Buffer -> Clip -> Dissolve GP workflow over bound outputs (#196)."""

from eval._stub import bootstrap_eval_session

gp = bootstrap_eval_session()

study = gp.analysis.Buffer("honua://services/test_service/1", "study_area", "500 Meters", dissolve_option="ALL")
buffered = gp.analysis.Buffer("honua://services/test_service/0", "roads_buf", "25 Meters", dissolve_option="NONE")
clipped = gp.analysis.Clip(buffered[0], study[0], "roads_clipped")
dissolved = gp.management.Dissolve(clipped[0], "roads_dissolved")
clip_count = int(gp.management.GetCount(clipped[0]))
dissolve_count = int(gp.management.GetCount(dissolved[0]))
print(f"buffer_clip_dissolve_chain ok clip={clip_count} dissolve={dissolve_count}")
from eval._emit import emit_response, feature_layer_fingerprint
fp = feature_layer_fingerprint(dissolved)
emit_response('buffer_clip_dissolve_chain', {**fp, 'clip_count': clip_count, 'dissolve_count': dissolve_count})
