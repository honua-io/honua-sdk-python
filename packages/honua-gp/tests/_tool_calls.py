"""How to call each process tool: the arguments it requires, and the values its options accept."""

from __future__ import annotations

from typing import Any

LAYER = "honua://services/test_service/0"
OTHER = "honua://services/test_service/1"
RASTER = b"geotiff"
BOUNDARY = "AQEAAAAAAAAAAAAAAAAAAAAAAAAA"
POINTS = {
    "type": "FeatureCollection",
    "features": [{"type": "Feature", "properties": {"z": 1}, "geometry": {"type": "Point", "coordinates": [0, 0]}}],
}

REQUIRED_ARGUMENTS: dict[str, dict[str, Any]] = {
    "analysis.Buffer": {
        "in_features": LAYER, "out_feature_class": "out", "buffer_distance_or_field": "5 Meters",
    },
    "analysis.Clip": {"in_features": LAYER, "clip_features": OTHER, "out_feature_class": "out"},
    "analysis.Intersect": {"in_features": [LAYER, OTHER], "out_feature_class": "out"},
    "analysis.Union": {"in_features": [LAYER, OTHER], "out_feature_class": "out"},
    "analysis.Erase": {"in_features": LAYER, "erase_features": OTHER, "out_feature_class": "out"},
    "analysis.SpatialJoin": {"target_features": LAYER, "join_features": OTHER, "out_feature_class": "out"},
    "analysis.Near": {"in_features": LAYER, "near_features": OTHER},
    "management.CalculateField": {"in_table": LAYER, "field": "total", "expression": "!count! * 2"},
    "management.Append": {"inputs": LAYER, "target": OTHER},
    "management.Merge": {"inputs": [LAYER, OTHER], "output": "out"},
    "management.Dissolve": {"in_features": LAYER, "out_feature_class": "out"},
    "management.Project": {"in_dataset": LAYER, "out_dataset": "out", "out_coor_system": 3857},
    "sa.Slope": {"in_raster": RASTER},
    "sa.Aspect": {"in_raster": RASTER},
    "sa.Hillshade": {"in_raster": RASTER},
    "sa.Contour": {"in_raster": RASTER, "interval": 10},
    "sa.Viewshed": {"in_raster": RASTER, "observer_x": 1, "observer_y": 2},
    "sa.Roughness": {"in_raster": RASTER},
    "sa.TPI": {"in_raster": RASTER},
    "sa.TRI": {"in_raster": RASTER},
    "sa.Clip": {"in_raster": RASTER, "boundary": BOUNDARY},
    "sa.Mosaic": {"in_rasters": [RASTER, RASTER]},
    "sa.Reclassify": {"in_raster": RASTER, "remap": "1:2"},
    "sa.ProjectRaster": {"in_raster": RASTER, "target_srid": 3857},
    "sa.Resample": {"in_raster": RASTER, "cell_size": 5},
    "sa.RasterCalculator": {"expression": "A+B", "in_rasters": [RASTER, RASTER]},
    "sa.Idw": {"in_point_features": POINTS},
    "sa.ZonalStatisticsAsTable": {"in_raster": RASTER, "zones": POINTS},
}

FILTER = "name = 'a AND b' AND count > 1"
DISTANCES = ("5 Meters", "2 Kilometers", "10 Feet", "1 Miles", "3 Yards")
SPATIAL_JOIN_MATCHES = ("INTERSECT", "CONTAINS", "WITHIN")
OPTION_VALUES: dict[str, dict[str, tuple[Any, ...]]] = {
    "analysis.Buffer": {
        "buffer_distance_or_field": DISTANCES, "line_side": ("FULL",), "line_end_type": ("ROUND",),
        "dissolve_option": ("NONE", "ALL"), "dissolve_field": (["name", "count"], "name;count"),
        "method": ("PLANAR",), "where_clause": (FILTER,),
    },
    "analysis.Clip": {"cluster_tolerance": ("",)},
    "analysis.Intersect": {"join_attributes": ("ALL",), "cluster_tolerance": ("",), "output_type": ("INPUT",)},
    "analysis.Union": {"join_attributes": ("ALL",), "cluster_tolerance": ("",), "gaps": ("GAPS", True)},
    "analysis.Erase": {"cluster_tolerance": ("",)},
    "analysis.SpatialJoin": {
        "join_operation": ("JOIN_ONE_TO_ONE",), "join_type": ("KEEP_ALL",), "field_mapping": ("",),
        "match_option": SPATIAL_JOIN_MATCHES, "search_radius": DISTANCES, "distance_field_name": ("",),
        "where_clause": (FILTER,),
    },
    "analysis.Near": {
        "search_radius": DISTANCES, "location": ("NO_LOCATION", False), "angle": ("NO_ANGLE", False),
        "method": ("PLANAR",), "field_names": ("",), "distance_unit": ("",),
    },
    "management.CalculateField": {
        "expression_type": ("PYTHON3", "PYTHON", "PYTHON_9.3", "SQL", "EXPRESSION"), "code_block": ("",),
        "field_type": ("",), "enforce_domains": ("NO_ENFORCE_DOMAINS", False), "where_clause": (FILTER,),
    },
    "management.Append": {
        "schema_type": ("NO_TEST",), "field_mapping": ({"name": "title"}, "name:title;count:total"), "subtype": ("",),
        "expression": (FILTER,),
    },
    "management.Merge": {"field_mappings": ("",), "add_source": ("NO_SOURCE_INFO", False)},
    "management.Dissolve": {
        "dissolve_field": ("name", ["name", "count"], "name;count"), "statistics_fields": ("",),
        "multi_part": ("MULTI_PART", True), "unsplit_lines": ("DISSOLVE_LINES", False), "where_clause": (FILTER,),
    },
    "management.Project": {
        "out_coor_system": (3857, "4326"), "transform_method": ("",), "in_coor_system": ("",),
        "preserve_shape": ("NO_PRESERVE_SHAPE", False), "max_deviation": ("",), "vertical": ("NO_VERTICAL", False),
    },
    "sa.Slope": {"z_factor": (2, 0.5)},
    "sa.Hillshade": {"azimuth": (315,), "altitude": (45.5,), "z_factor": (2,)},
    "sa.Contour": {"interval": (0.5,), "base": (0, -10)},
    "sa.Viewshed": {
        "observer_x": (-1.5,), "observer_y": (2,), "observer_height": (2,), "target_height": (0,),
        "max_distance": (500,),
    },
    "sa.Roughness": {"window_radius": (1,)},
    "sa.TPI": {"window_radius": (1,)},
    "sa.TRI": {"window_radius": (1,)},
    "sa.Clip": {"boundary_srid": (4326,)},
    "sa.Reclassify": {"remap": ("0..10:1;10..20:2",), "default_value": (0,), "no_data": (-9999,)},
    "sa.ProjectRaster": {"target_srid": (4326, "3857")},
    "sa.Resample": {"cell_size": (0.5,), "cell_size_y": (10,)},
    "sa.RasterCalculator": {"no_data": (-9999,)},
    "sa.Idw": {"z_field": ("z",), "power": (2,), "radius": (100.5,), "smoothing": (0,)},
    "sa.ZonalStatisticsAsTable": {"band": (1,)},
}
"""Values that each option accepts. The raster options with a list of allowed values are read from the description."""
