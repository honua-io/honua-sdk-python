-- Declare created_at as test_service layer 0's temporal column in the active Metadata v2 snapshot.
WITH updated_documents AS (
    SELECT snapshot.environment, snapshot.revision, jsonb_set(
        snapshot.document,
        '{storageBindings}',
        (
            SELECT jsonb_agg(
                CASE WHEN binding.value #>> '{metadata,id}' = 'storage-layer-0'
                    THEN jsonb_set(binding.value, '{options,temporalColumn}', '"created_at"')
                    ELSE binding.value
                END ORDER BY binding.position
            )
            FROM jsonb_array_elements(snapshot.document->'storageBindings')
                WITH ORDINALITY AS binding(value, position)
        )
    ) AS document
    FROM honua.metadata_v2_snapshots AS snapshot
    JOIN honua.metadata_v2_current AS current USING (environment, revision)
), updated_snapshots AS (
    UPDATE honua.metadata_v2_snapshots AS snapshot
    SET document = updated.document, etag = '"' || md5(updated.document::text) || '"'
    FROM updated_documents AS updated
    WHERE (snapshot.environment, snapshot.revision) = (updated.environment, updated.revision)
    RETURNING snapshot.environment, snapshot.revision, snapshot.etag
)
UPDATE honua.metadata_v2_current AS current
SET etag = updated.etag
FROM updated_snapshots AS updated
WHERE (current.environment, current.revision) = (updated.environment, updated.revision);
