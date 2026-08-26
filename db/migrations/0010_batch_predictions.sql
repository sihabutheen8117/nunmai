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
            'prediction.batch_completed', 'model.archived',
            'champion.promoted', 'champion.rolled_back'
        ));

CREATE TABLE batch_prediction_jobs (
    batch_job_id TEXT PRIMARY KEY CHECK (batch_job_id ~ '^run_[0-9a-f-]{36}$'),
    organization_id TEXT NOT NULL REFERENCES organizations(id),
    project_id TEXT NOT NULL,
    deployment_id TEXT NOT NULL,
    model_version_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status = 'succeeded'),
    package_manifest_sha256 TEXT NOT NULL CHECK (package_manifest_sha256 ~ '^[0-9a-f]{64}$'),
    input_sha256 TEXT NOT NULL CHECK (input_sha256 ~ '^[0-9a-f]{64}$'),
    output_sha256 TEXT NOT NULL CHECK (output_sha256 ~ '^[0-9a-f]{64}$'),
    manifest JSONB NOT NULL,
    manifest_sha256 TEXT NOT NULL CHECK (manifest_sha256 ~ '^[0-9a-f]{64}$'),
    idempotency_key TEXT NOT NULL,
    submitted_at TIMESTAMPTZ NOT NULL,
    started_at TIMESTAMPTZ NOT NULL CHECK (started_at >= submitted_at),
    completed_at TIMESTAMPTZ NOT NULL CHECK (completed_at >= started_at),
    requested_by TEXT NOT NULL CHECK (requested_by ~ '^(usr|svc)_[0-9a-f-]{36}$'),
    executed_by TEXT NOT NULL CHECK (executed_by ~ '^svc_[0-9a-f-]{36}$'),
    schema_version TEXT NOT NULL DEFAULT '1.0.0',
    CONSTRAINT batch_prediction_jobs_project_fk
        FOREIGN KEY (project_id, organization_id)
        REFERENCES projects (id, organization_id),
    CONSTRAINT batch_prediction_jobs_package_fk
        FOREIGN KEY (deployment_id, organization_id)
        REFERENCES model_packages (deployment_id, organization_id),
    CONSTRAINT batch_prediction_jobs_model_fk
        FOREIGN KEY (model_version_id, organization_id)
        REFERENCES model_versions (id, organization_id),
    CONSTRAINT batch_prediction_jobs_id_organization_uq
        UNIQUE (batch_job_id, organization_id),
    CONSTRAINT batch_prediction_jobs_tenant_idempotency_uq
        UNIQUE (organization_id, project_id, idempotency_key)
);

CREATE INDEX batch_prediction_jobs_project_time_idx
    ON batch_prediction_jobs (organization_id, project_id, completed_at DESC);

ALTER TABLE batch_prediction_jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE batch_prediction_jobs FORCE ROW LEVEL SECURITY;
CREATE POLICY batch_prediction_jobs_tenant_select ON batch_prediction_jobs
    FOR SELECT USING (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
CREATE POLICY batch_prediction_jobs_tenant_insert ON batch_prediction_jobs
    FOR INSERT WITH CHECK (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
