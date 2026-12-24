-- Let a spatial join read the fields of layer 1. The client-compat seed also publishes a raster layer with the same
-- storage layer id, and the server looks a layer's fields up by that id alone and takes the first entry, which has
-- none. This moves the feature layer's entry to the front.
BEGIN;
-- The running server publishes its own metadata revisions; hold them back until this one is stored.
SELECT environment FROM honua.metadata_v2_current ORDER BY environment FOR UPDATE;

WITH reordered AS (
    SELECT snapshot.environment, snapshot.revision, jsonb_set(snapshot.document, '{storageBindings}', (
        SELECT jsonb_agg(entry ORDER BY entry #>> '{metadata,id}' <> 'storage-layer-1', position)
        FROM jsonb_array_elements(snapshot.document->'storageBindings') WITH ORDINALITY AS bindings(entry, position)
    )) AS document
    FROM honua.metadata_v2_snapshots AS snapshot
    JOIN honua.metadata_v2_current AS current USING (environment, revision)
)
UPDATE honua.metadata_v2_snapshots AS snapshot
SET document = reordered.document, etag = '"' || md5(reordered.document::text) || '"'
FROM reordered
WHERE (snapshot.environment, snapshot.revision) = (reordered.environment, reordered.revision);

UPDATE honua.metadata_v2_current AS current
SET etag = snapshot.etag
FROM honua.metadata_v2_snapshots AS snapshot
WHERE (current.environment, current.revision) = (snapshot.environment, snapshot.revision);

COMMIT;
