-- Publish large_layer, a feature service whose only layer holds 12,000 points and so spans many
-- response pages. Its metadata copies the empty scratch layer 11 of test_service.
BEGIN;
-- The running server publishes its own metadata revisions; hold them back until this one is stored.
SELECT environment FROM honua.metadata_v2_current ORDER BY environment FOR UPDATE;

CREATE TEMP TABLE large_layer_seed AS
SELECT 11 AS template_layer_id, 12000 AS layer_id, 'large_layer' AS service_name, 12000 AS row_count;

DELETE FROM honua.features WHERE layer_id = (SELECT layer_id FROM large_layer_seed);
INSERT INTO honua.features (layer_id, geometry, attributes)
SELECT seed.layer_id,
       ST_SetSRID(ST_MakePoint(-122.5 + (position % 150) * 0.001, 37.7 + (position / 150) * 0.001), 4326),
       jsonb_build_object('name', 'point-' || position, 'status', 'active')
FROM large_layer_seed AS seed, generate_series(1, seed.row_count) AS position;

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
        SELECT jsonb_agg(jsonb_set(replace(entry::text, names.template_layer, names.layer)::jsonb,
            '{metadata,name}', to_jsonb('Large Layer'::text)))
        FROM jsonb_array_elements(documents.document->'resources') AS entry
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
