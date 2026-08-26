ALTER TABLE artifact_orphan_candidates
    DROP CONSTRAINT artifact_orphan_candidates_reason_check,
    DROP CONSTRAINT artifact_orphan_candidates_source_resource_type_check,
    DROP CONSTRAINT artifact_orphan_candidates_source_resource_id_check,
    ADD CONSTRAINT artifact_orphan_candidates_reason_check
        CHECK (reason IN (
            'delayed_label_publication_race', 'partial_publication',
            'abandoned_staging'
        )),
    ADD CONSTRAINT artifact_orphan_candidates_source_resource_type_check
        CHECK (source_resource_type IN (
            'label_batch', 'run', 'dataset_version'
        )),
    ADD CONSTRAINT artifact_orphan_candidates_source_resource_id_check
        CHECK (
            (source_resource_type = 'label_batch'
                AND source_resource_id ~ '^lbl_[0-9a-f-]{36}$')
            OR (source_resource_type = 'run'
                AND source_resource_id ~ '^run_[0-9a-f-]{36}$')
            OR (source_resource_type = 'dataset_version'
                AND source_resource_id ~ '^dsv_[0-9a-f-]{36}$')
        );
