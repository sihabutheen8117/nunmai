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
            'monitoring.report_created', 'model.archived',
            'champion.promoted', 'champion.rolled_back'
        ));

CREATE TABLE delayed_label_batches (
    label_batch_id TEXT PRIMARY KEY CHECK (label_batch_id ~ '^lbl_[0-9a-f-]{36}$'),
    organization_id TEXT NOT NULL REFERENCES organizations(id),
    project_id TEXT NOT NULL,
    batch_job_id TEXT NOT NULL,
    deployment_id TEXT NOT NULL,
    model_version_id TEXT NOT NULL,
    prediction_manifest_sha256 TEXT NOT NULL
        CHECK (prediction_manifest_sha256 ~ '^[0-9a-f]{64}$'),
    label_artifact_sha256 TEXT NOT NULL
        CHECK (label_artifact_sha256 ~ '^[0-9a-f]{64}$'),
    manifest JSONB NOT NULL,
    manifest_sha256 TEXT NOT NULL CHECK (manifest_sha256 ~ '^[0-9a-f]{64}$'),
    idempotency_key TEXT NOT NULL,
    received_at TIMESTAMPTZ NOT NULL,
    requested_by TEXT NOT NULL CHECK (requested_by ~ '^(usr|svc)_[0-9a-f-]{36}$'),
    created_by TEXT NOT NULL CHECK (created_by ~ '^svc_[0-9a-f-]{36}$'),
    schema_version TEXT NOT NULL DEFAULT '1.0.0',
    CONSTRAINT delayed_labels_project_fk
        FOREIGN KEY (project_id, organization_id)
        REFERENCES projects (id, organization_id),
    CONSTRAINT delayed_labels_prediction_fk
        FOREIGN KEY (batch_job_id, organization_id)
        REFERENCES batch_prediction_jobs (batch_job_id, organization_id),
    CONSTRAINT delayed_labels_package_fk
        FOREIGN KEY (deployment_id, organization_id)
        REFERENCES model_packages (deployment_id, organization_id),
    CONSTRAINT delayed_labels_model_fk
        FOREIGN KEY (model_version_id, organization_id)
        REFERENCES model_versions (id, organization_id),
    CONSTRAINT delayed_labels_id_organization_uq
        UNIQUE (label_batch_id, organization_id),
    CONSTRAINT delayed_labels_one_batch_per_prediction_uq
        UNIQUE (organization_id, project_id, batch_job_id),
    CONSTRAINT delayed_labels_tenant_idempotency_uq
        UNIQUE (organization_id, project_id, idempotency_key)
);

CREATE INDEX delayed_labels_project_time_idx
    ON delayed_label_batches (organization_id, project_id, received_at DESC);

CREATE TABLE monitoring_reports (
    monitoring_report_id TEXT PRIMARY KEY
        CHECK (monitoring_report_id ~ '^mon_[0-9a-f-]{36}$'),
    organization_id TEXT NOT NULL REFERENCES organizations(id),
    project_id TEXT NOT NULL,
    label_batch_id TEXT NOT NULL,
    batch_job_id TEXT NOT NULL,
    deployment_id TEXT NOT NULL,
    model_version_id TEXT NOT NULL,
    label_manifest_sha256 TEXT NOT NULL
        CHECK (label_manifest_sha256 ~ '^[0-9a-f]{64}$'),
    engine_snapshot_sha256 TEXT NOT NULL
        CHECK (engine_snapshot_sha256 ~ '^[0-9a-f]{64}$'),
    manifest JSONB NOT NULL,
    manifest_sha256 TEXT NOT NULL CHECK (manifest_sha256 ~ '^[0-9a-f]{64}$'),
    idempotency_key TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    requested_by TEXT NOT NULL CHECK (requested_by ~ '^(usr|svc)_[0-9a-f-]{36}$'),
    created_by TEXT NOT NULL CHECK (created_by ~ '^svc_[0-9a-f-]{36}$'),
    schema_version TEXT NOT NULL DEFAULT '1.0.0',
    CONSTRAINT monitoring_reports_project_fk
        FOREIGN KEY (project_id, organization_id)
        REFERENCES projects (id, organization_id),
    CONSTRAINT monitoring_reports_labels_fk
        FOREIGN KEY (label_batch_id, organization_id)
        REFERENCES delayed_label_batches (label_batch_id, organization_id),
    CONSTRAINT monitoring_reports_prediction_fk
        FOREIGN KEY (batch_job_id, organization_id)
        REFERENCES batch_prediction_jobs (batch_job_id, organization_id),
    CONSTRAINT monitoring_reports_package_fk
        FOREIGN KEY (deployment_id, organization_id)
        REFERENCES model_packages (deployment_id, organization_id),
    CONSTRAINT monitoring_reports_model_fk
        FOREIGN KEY (model_version_id, organization_id)
        REFERENCES model_versions (id, organization_id),
    CONSTRAINT monitoring_reports_one_per_label_uq
        UNIQUE (organization_id, project_id, label_batch_id),
    CONSTRAINT monitoring_reports_tenant_idempotency_uq
        UNIQUE (organization_id, project_id, idempotency_key)
);

CREATE INDEX monitoring_reports_project_time_idx
    ON monitoring_reports (organization_id, project_id, created_at DESC);

ALTER TABLE delayed_label_batches ENABLE ROW LEVEL SECURITY;
ALTER TABLE delayed_label_batches FORCE ROW LEVEL SECURITY;
CREATE POLICY delayed_label_batches_tenant_select ON delayed_label_batches
    FOR SELECT USING (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
CREATE POLICY delayed_label_batches_tenant_insert ON delayed_label_batches
    FOR INSERT WITH CHECK (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );

ALTER TABLE monitoring_reports ENABLE ROW LEVEL SECURITY;
ALTER TABLE monitoring_reports FORCE ROW LEVEL SECURITY;
CREATE POLICY monitoring_reports_tenant_select ON monitoring_reports
    FOR SELECT USING (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
CREATE POLICY monitoring_reports_tenant_insert ON monitoring_reports
    FOR INSERT WITH CHECK (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
