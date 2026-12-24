-- Let a process read layers 0 and 1. The client-compat seed also publishes a raster layer with each of these storage
-- layer ids, and the server looks a layer up by that id alone and takes the first entry. This moves the entries of the
-- feature layers to the front.
BEGIN;
-- The running server publishes its own metadata revisions; hold them back until this one is stored.
SELECT environment FROM honua.metadata_v2_current ORDER BY environment FOR UPDATE;

WITH reordered AS (
    SELECT snapshot.environment, snapshot.revision, jsonb_set(snapshot.document, '{storageBindings}', (
        SELECT jsonb_agg(entry ORDER BY entry #>> '{metadata,id}' NOT IN ('storage-layer-0', 'storage-layer-1'), position)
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
