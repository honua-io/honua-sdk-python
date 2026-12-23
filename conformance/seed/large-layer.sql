-- Publish large_layer, a feature service whose only layer holds 50,000 parcels in UTM zone 10N and so spans
-- many response pages. Every tenth parcel has a hole, every twentieth has no geometry and every fifth has no
-- note. Object ids are consecutive. Its metadata copies the empty scratch layer 11 of test_service.
BEGIN;
-- The running server publishes its own metadata revisions; hold them back until this one is stored.
SELECT environment FROM honua.metadata_v2_current ORDER BY environment FOR UPDATE;

CREATE TEMP TABLE large_layer_seed AS
SELECT 11 AS template_layer_id, 12000 AS layer_id, 'large_layer' AS service_name, 50000 AS row_count,
       12000000 AS object_id_base, 26910 AS srid;

DELETE FROM honua.features WHERE layer_id = (SELECT layer_id FROM large_layer_seed);
WITH parcels AS (
    SELECT seed.*, position,
           540000 + (position % 250) * 20 AS west, 4173000 + (position / 250) * 20 AS south
    FROM large_layer_seed AS seed, generate_series(1, seed.row_count) AS position
)
INSERT INTO honua.features (objectid, layer_id, geometry, attributes)
SELECT object_id_base + position, layer_id,
       CASE
           WHEN position % 20 = 0 THEN NULL
           WHEN position % 10 = 0 THEN ST_Difference(
               ST_MakeEnvelope(west, south, west + 16, south + 16, srid),
               ST_MakeEnvelope(west + 4, south + 4, west + 12, south + 12, srid))
           ELSE ST_MakeEnvelope(west, south, west + 16, south + 16, srid)
       END,
       jsonb_build_object('name', 'parcel-' || position, 'status', 'active', 'zone', position % 7,
                          'note', CASE WHEN position % 5 = 0 THEN NULL ELSE 'note-' || position END)
FROM parcels;

CREATE TEMP TABLE large_layer_settings AS
SELECT jsonb_build_object(
    'metadata', jsonb_build_object('id', 'res-layer-' || seed.layer_id, 'name', 'Large Layer', 'title', 'Large Layer'),
    'spatial', jsonb_build_object(
        'geometryType', 'polygon',
        'spatialReference', jsonb_build_object('crs', 'EPSG:' || seed.srid, 'srid', seed.srid, 'isGeographic', false),
        'bbox', jsonb_build_object('west', ST_XMin(extent), 'south', ST_YMin(extent),
                                   'east', ST_XMax(extent), 'north', ST_YMax(extent))),
    'schemaFields', '[
        {"name": "objectid", "type": "integer", "nullable": false, "semanticRoles": ["id.primary"]},
        {"name": "name", "type": "string", "editable": true, "nullable": true},
        {"name": "status", "type": "string", "editable": true, "nullable": true},
        {"name": "zone", "type": "integer", "editable": true, "nullable": true},
        {"name": "note", "type": "string", "editable": true, "nullable": true},
        {"name": "shape", "type": "geometry", "nullable": true, "semanticRoles": ["geometry.primary"]}
    ]'::jsonb
) AS resource
FROM large_layer_seed AS seed, LATERAL (
    SELECT ST_Extent(ST_Transform(geometry, 4326)) AS extent FROM honua.features WHERE layer_id = seed.layer_id
) AS bounds;

CREATE TEMP TABLE large_layer_documents AS
WITH documents AS (
    SELECT snapshot.environment, snapshot.revision, snapshot.document
    FROM honua.metadata_v2_snapshots AS snapshot
    JOIN honua.metadata_v2_current AS current USING (environment, revision)
), names AS (
    SELECT layer_id, service_name,
           'layer-' || template_layer_id AS template_layer, 'layer-' || layer_id AS layer,
           'pub-test-service-feature-' || template_layer_id AS template_publication,
           'svc-large-layer-feature' AS service_id, 'pub-large-layer-feature' AS publication_id
    FROM large_layer_seed
)
SELECT documents.environment, documents.revision, documents.document || jsonb_build_object(
    'resources', (documents.document->'resources') || (
        SELECT jsonb_agg(replace(entry::text, names.template_layer, names.layer)::jsonb || settings.resource)
        FROM jsonb_array_elements(documents.document->'resources') AS entry CROSS JOIN large_layer_settings AS settings
        WHERE entry #>> '{metadata,id}' = 'res-' || names.template_layer
    ),
    'storageBindings', (documents.document->'storageBindings') || (
        SELECT jsonb_agg(replace(entry::text, names.template_layer, names.layer)::jsonb
            || jsonb_build_object('storageLayerId', names.layer_id))
        FROM jsonb_array_elements(documents.document->'storageBindings') AS entry
        WHERE entry #>> '{metadata,id}' = 'storage-' || names.template_layer
    ),
    'services', (documents.document->'services') || (
        SELECT jsonb_agg(entry || jsonb_build_object('metadata', jsonb_build_object(
            'id', names.service_id, 'name', names.service_name, 'title', names.service_name)))
        FROM jsonb_array_elements(documents.document->'services') AS entry
        WHERE entry #>> '{metadata,id}' = 'svc-test-service-feature'
    ),
    'publications', (documents.document->'publications') || (
        SELECT jsonb_agg(replace(entry::text, names.template_layer, names.layer)::jsonb || jsonb_build_object(
            'metadata', jsonb_build_object('id', names.publication_id, 'name', '0'),
            'serviceId', names.service_id, 'path', '0', 'layerIndex', 0, 'serviceLocalId', '0'))
        FROM jsonb_array_elements(documents.document->'publications') AS entry
        WHERE entry #>> '{metadata,id}' = names.template_publication
    )
) AS document
FROM documents CROSS JOIN names;

UPDATE honua.metadata_v2_snapshots AS snapshot
SET document = extended.document, etag = '"' || md5(extended.document::text) || '"'
FROM large_layer_documents AS extended
WHERE (snapshot.environment, snapshot.revision) = (extended.environment, extended.revision);

UPDATE honua.metadata_v2_current AS current
SET etag = snapshot.etag
FROM honua.metadata_v2_snapshots AS snapshot
WHERE (current.environment, current.revision) = (snapshot.environment, snapshot.revision);

COMMIT;
ANALYZE honua.features;
