-- Register layer 1 of test_service. A spatial join refuses to join a layer with itself, so the joins in the
-- geoprocessing eval need a second layer. Its points coincide with points of layer 0, and both the intersects
-- and the within-a-distance join return matches.
--
-- This runs after the server's migrations and before its client-compat seed, which publishes every layer it finds.
-- The high object ids keep the ids that the seed hands out to layer 0 unchanged.

INSERT INTO honua.services (service_name) VALUES ('test_service') ON CONFLICT (service_name) DO NOTHING;

INSERT INTO honua.layers (
    layer_id, layer_name, description, table_schema, table_name,
    geometry_type, srid, extent, default_visibility
)
VALUES (
    1, 'Join Layer', 'Second layer so analytics.spatial-join has a distinct join target',
    'honua', 'features', 'Point', 4326,
    ST_MakeEnvelope(-122.5, 37.7, -122.35, 37.84, 4326), true
)
ON CONFLICT (layer_id) DO UPDATE SET
    layer_name = EXCLUDED.layer_name,
    description = EXCLUDED.description,
    table_schema = EXCLUDED.table_schema,
    table_name = EXCLUDED.table_name,
    geometry_type = EXCLUDED.geometry_type,
    srid = EXCLUDED.srid,
    extent = EXCLUDED.extent,
    default_visibility = EXCLUDED.default_visibility;

UPDATE honua.layers
SET metadata = jsonb_build_object('accessPolicy', jsonb_build_object('allowAnonymous', true))
WHERE layer_id = 1;

INSERT INTO honua.layer_fields (
    layer_id, field_name, field_type, field_order,
    max_length, nullable, default_value, description
)
VALUES
    (1, 'objectid', 'Integer', 0, NULL, false, NULL, 'Object ID'),
    (1, 'zone', 'String', 1, 64, true, NULL, 'Zone label')
ON CONFLICT (layer_id, field_name) DO NOTHING;

INSERT INTO honua.service_layers (service_name, layer_id, layer_order)
VALUES ('test_service', 1, 1)
ON CONFLICT (service_name, layer_id) DO NOTHING;

INSERT INTO honua.features (objectid, layer_id, geometry, attributes)
OVERRIDING SYSTEM VALUE
SELECT objectid, 1, ST_SetSRID(ST_GeomFromText(wkt), 4326), jsonb_build_object('zone', zone)
FROM (
    VALUES
        (900001, 'POINT(-122.4900 37.7100)', 'zone-a'),
        (900002, 'POINT(-122.4600 37.7300)', 'zone-b'),
        (900003, 'POINT(-122.4000 37.7700)', 'zone-c')
) AS seed(objectid, wkt, zone)
ON CONFLICT DO NOTHING;
