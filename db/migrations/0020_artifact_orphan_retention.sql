ALTER TABLE audit_events
    DROP CONSTRAINT audit_events_action_ck,
    ADD CONSTRAINT audit_events_action_ck
        CHECK (action IN (
            'organization.created', 'project.created', 'source.created',
            'source.tested', 'source.discovered', 'snapshot.requested',
            'snapshot.published', 'snapshot.failed', 'plan.validated',
            'approval.requested', 'approval.decided', 'preparation.completed',
            'model.registered', 'model.nominated', 'model.accepted',
            'model.rejected', 'deployment.packaged',
            'prediction.batch_submitted', 'prediction.batch_queued',
            'prediction.batch_started', 'prediction.batch_retry_requested',
            'prediction.batch_cancellation_requested',
            'prediction.batch_cancelled', 'prediction.batch_failed',
            'prediction.batch_completed', 'label.batch_ingested',
            'monitoring.report_created', 'monitoring.alerts_evaluated',
            'retraining.proposal_created',
            'retraining.execution_authorized',
            'retraining.comparison_completed',
            'artifact.orphan_registered', 'artifact.orphan_resolved',
            'model.archived', 'champion.promoted', 'champion.rolled_back'
        ));

CREATE TABLE artifact_orphan_candidates (
    orphan_id TEXT PRIMARY KEY CHECK (orphan_id ~ '^obj_[0-9a-f-]{36}$'),
    organization_id TEXT NOT NULL REFERENCES organizations(id),
    project_id TEXT NOT NULL,
    artifact_uri TEXT NOT NULL CHECK (
        artifact_uri LIKE 'nunmai://tenants/%'
    ),
    artifact_sha256 TEXT NOT NULL CHECK (artifact_sha256 ~ '^[0-9a-f]{64}$'),
    byte_size BIGINT NOT NULL CHECK (byte_size > 0),
    reason TEXT NOT NULL CHECK (reason = 'delayed_label_publication_race'),
    source_resource_type TEXT NOT NULL CHECK (source_resource_type = 'label_batch'),
    source_resource_id TEXT NOT NULL CHECK (
        source_resource_id ~ '^lbl_[0-9a-f-]{36}$'
    ),
    discovered_at TIMESTAMPTZ NOT NULL,
    delete_after TIMESTAMPTZ NOT NULL CHECK (
        delete_after >= discovered_at + INTERVAL '24 hours'
    ),
    candidate JSONB NOT NULL,
    candidate_sha256 TEXT NOT NULL CHECK (candidate_sha256 ~ '^[0-9a-f]{64}$'),
    created_by TEXT NOT NULL CHECK (created_by ~ '^svc_[0-9a-f-]{36}$'),
    schema_version TEXT NOT NULL DEFAULT '1.0.0',
    CONSTRAINT artifact_orphans_project_fk
        FOREIGN KEY (project_id, organization_id)
        REFERENCES projects (id, organization_id),
    CONSTRAINT artifact_orphans_id_organization_uq
        UNIQUE (orphan_id, organization_id),
    CONSTRAINT artifact_orphans_uri_uq
        UNIQUE (organization_id, project_id, artifact_uri)
);

CREATE INDEX artifact_orphans_eligible_idx
    ON artifact_orphan_candidates (
        organization_id, project_id, delete_after, orphan_id
    );

CREATE TABLE artifact_orphan_resolutions (
    resolution_id TEXT PRIMARY KEY CHECK (resolution_id ~ '^obj_[0-9a-f-]{36}$'),
    orphan_id TEXT NOT NULL,
    organization_id TEXT NOT NULL REFERENCES organizations(id),
    project_id TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN (
        'deleted', 'already_missing', 'retained_reference',
        'blocked_fingerprint_mismatch'
    )),
    artifact_deleted BOOLEAN NOT NULL,
    resolution JSONB NOT NULL,
    resolution_sha256 TEXT NOT NULL CHECK (resolution_sha256 ~ '^[0-9a-f]{64}$'),
    resolved_at TIMESTAMPTZ NOT NULL,
    created_by TEXT NOT NULL CHECK (created_by ~ '^svc_[0-9a-f-]{36}$'),
    schema_version TEXT NOT NULL DEFAULT '1.0.0',
    CONSTRAINT artifact_orphan_resolutions_candidate_fk
        FOREIGN KEY (orphan_id, organization_id)
        REFERENCES artifact_orphan_candidates (orphan_id, organization_id),
    CONSTRAINT artifact_orphan_resolutions_project_fk
        FOREIGN KEY (project_id, organization_id)
        REFERENCES projects (id, organization_id),
    CONSTRAINT artifact_orphan_resolutions_one_per_candidate_uq
        UNIQUE (orphan_id, organization_id),
    CONSTRAINT artifact_orphan_resolution_delete_shape_ck
        CHECK (artifact_deleted = (outcome = 'deleted'))
);

ALTER TABLE artifact_orphan_candidates ENABLE ROW LEVEL SECURITY;
ALTER TABLE artifact_orphan_candidates FORCE ROW LEVEL SECURITY;
CREATE POLICY artifact_orphan_candidates_tenant_select
    ON artifact_orphan_candidates
    FOR SELECT USING (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
CREATE POLICY artifact_orphan_candidates_tenant_insert
    ON artifact_orphan_candidates
    FOR INSERT WITH CHECK (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );

ALTER TABLE artifact_orphan_resolutions ENABLE ROW LEVEL SECURITY;
ALTER TABLE artifact_orphan_resolutions FORCE ROW LEVEL SECURITY;
CREATE POLICY artifact_orphan_resolutions_tenant_select
    ON artifact_orphan_resolutions
    FOR SELECT USING (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
CREATE POLICY artifact_orphan_resolutions_tenant_insert
    ON artifact_orphan_resolutions
    FOR INSERT WITH CHECK (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );

GRANT SELECT, INSERT ON TABLE artifact_orphan_candidates TO nunmai_app;
GRANT SELECT, INSERT ON TABLE artifact_orphan_resolutions TO nunmai_app;
