"""Spatial selection via management.SelectLayerByLocation."""

from eval._emit import emit_response
from eval._stub import bootstrap_eval_session

gp = bootstrap_eval_session()

gp.management.MakeFeatureLayer("honua://services/test_service/0", "roads_lyr")
selection = gp.management.SelectLayerByLocation(
    "roads_lyr",
    "INTERSECT",
    "honua://services/test_service/1",
)
count = int(gp.management.GetCount("roads_lyr"))
with gp.da.SearchCursor("roads_lyr", ["name"]) as cursor:
    names = sorted(str(row[0]) for row in cursor if row[0] is not None)
print(f"select_by_location ok count={count} selected={len(names)}")
emit_response(
    "select_by_location",
    {"count": count, "selected_names": names, "selection_count": int(selection)},
)
