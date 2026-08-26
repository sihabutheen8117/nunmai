ALTER TABLE delayed_label_batches
    DROP CONSTRAINT delayed_labels_one_batch_per_prediction_uq,
    ADD COLUMN sequence_number INTEGER NOT NULL DEFAULT 1
        CHECK (sequence_number > 0 AND sequence_number <= 50000),
    ADD COLUMN previous_label_batch_id TEXT NULL
        CHECK (
            previous_label_batch_id IS NULL
            OR previous_label_batch_id ~ '^lbl_[0-9a-f-]{36}$'
        ),
    ADD COLUMN previous_label_manifest_sha256 TEXT NULL
        CHECK (
            previous_label_manifest_sha256 IS NULL
            OR previous_label_manifest_sha256 ~ '^[0-9a-f]{64}$'
        ),
    ADD CONSTRAINT delayed_labels_prediction_sequence_uq
        UNIQUE (organization_id, project_id, batch_job_id, sequence_number),
    ADD CONSTRAINT delayed_labels_previous_pair_ck
        CHECK (
            (previous_label_batch_id IS NULL)
            = (previous_label_manifest_sha256 IS NULL)
        ),
    ADD CONSTRAINT delayed_labels_previous_fk
        FOREIGN KEY (previous_label_batch_id, organization_id)
        REFERENCES delayed_label_batches (label_batch_id, organization_id);

CREATE TABLE delayed_label_memberships (
    organization_id TEXT NOT NULL REFERENCES organizations(id),
    project_id TEXT NOT NULL,
    batch_job_id TEXT NOT NULL,
    label_batch_id TEXT NOT NULL,
    prediction_membership_sha256 TEXT NOT NULL
        CHECK (prediction_membership_sha256 ~ '^[0-9a-f]{64}$'),
    CONSTRAINT delayed_label_memberships_project_fk
        FOREIGN KEY (project_id, organization_id)
        REFERENCES projects (id, organization_id),
    CONSTRAINT delayed_label_memberships_prediction_fk
        FOREIGN KEY (batch_job_id, organization_id)
        REFERENCES batch_prediction_jobs (batch_job_id, organization_id),
    CONSTRAINT delayed_label_memberships_batch_fk
        FOREIGN KEY (label_batch_id, organization_id)
        REFERENCES delayed_label_batches (label_batch_id, organization_id),
    CONSTRAINT delayed_label_memberships_prediction_uq
        UNIQUE (
            organization_id,
            project_id,
            batch_job_id,
            prediction_membership_sha256
        )
);

CREATE INDEX delayed_label_memberships_batch_idx
    ON delayed_label_memberships (
        organization_id,
        project_id,
        label_batch_id
    );

ALTER TABLE delayed_label_memberships ENABLE ROW LEVEL SECURITY;
ALTER TABLE delayed_label_memberships FORCE ROW LEVEL SECURITY;
CREATE POLICY delayed_label_memberships_tenant_select
    ON delayed_label_memberships
    FOR SELECT USING (
        organization_id = NULLIF(
            current_setting('app.current_organization_id', true),
            ''
        )
    );
CREATE POLICY delayed_label_memberships_tenant_insert
    ON delayed_label_memberships
    FOR INSERT WITH CHECK (
        organization_id = NULLIF(
            current_setting('app.current_organization_id', true),
            ''
        )
    );

COMMENT ON COLUMN delayed_label_memberships.prediction_membership_sha256 IS
    'Tenant/project/job-bound one-way commitment used only to reject overlapping label increments.';
