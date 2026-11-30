"""Distance-based spatial selection via management.SelectLayerByLocation."""

from eval._emit import emit_response
from eval._stub import bootstrap_eval_session

gp = bootstrap_eval_session()

gp.management.MakeFeatureLayer("honua://services/test_service/0", "roads_lyr")
selection = gp.SelectLayerByLocation_management(
    "roads_lyr",
    "WITHIN_A_DISTANCE",
    "honua://services/test_service/1",
    search_distance="100 Meters",
)
count = int(gp.management.GetCount("roads_lyr"))
print(f"select_by_location_distance ok count={count}")
emit_response(
    "select_by_location_distance",
    {"count": count, "selection_count": int(selection)},
)
