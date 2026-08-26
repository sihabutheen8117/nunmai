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
            'retraining.comparison_completed', 'model.archived',
            'champion.promoted', 'champion.rolled_back'
        ));

CREATE TABLE retraining_candidate_comparisons (
    comparison_id TEXT PRIMARY KEY
        CHECK (comparison_id ~ '^rtc_[0-9a-f-]{36}$'),
    authorization_id TEXT NOT NULL
        CHECK (authorization_id ~ '^rta_[0-9a-f-]{36}$'),
    challenger_id TEXT NOT NULL CHECK (challenger_id ~ '^chl_[0-9a-f-]{36}$'),
    execution_run_id TEXT NOT NULL CHECK (execution_run_id ~ '^run_[0-9a-f-]{36}$'),
    organization_id TEXT NOT NULL REFERENCES organizations(id),
    project_id TEXT NOT NULL,
    proposal_id TEXT NOT NULL CHECK (proposal_id ~ '^rtp_[0-9a-f-]{36}$'),
    monitoring_report_id TEXT NOT NULL,
    plan_id TEXT NOT NULL,
    preparation_run_id TEXT NOT NULL,
    prediction_batch_job_id TEXT NOT NULL,
    incumbent_deployment_id TEXT NOT NULL,
    incumbent_model_version_id TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('comparison_passed', 'no_go')),
    authorization_manifest JSONB NOT NULL,
    authorization_sha256 TEXT NOT NULL
        CHECK (authorization_sha256 ~ '^[0-9a-f]{64}$'),
    manifest JSONB NOT NULL,
    manifest_sha256 TEXT NOT NULL CHECK (manifest_sha256 ~ '^[0-9a-f]{64}$'),
    idempotency_key TEXT NOT NULL,
    authorized_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL CHECK (created_at >= authorized_at),
    requested_by TEXT NOT NULL CHECK (requested_by ~ '^usr_[0-9a-f-]{36}$'),
    created_by TEXT NOT NULL CHECK (created_by ~ '^svc_[0-9a-f-]{36}$'),
    schema_version TEXT NOT NULL DEFAULT '1.0.0',
    CONSTRAINT retraining_comparisons_project_fk
        FOREIGN KEY (project_id, organization_id)
        REFERENCES projects (id, organization_id),
    CONSTRAINT retraining_comparisons_proposal_fk
        FOREIGN KEY (proposal_id, organization_id)
        REFERENCES monitoring_alert_evaluations (proposal_id, organization_id),
    CONSTRAINT retraining_comparisons_report_fk
        FOREIGN KEY (monitoring_report_id, organization_id)
        REFERENCES monitoring_reports (monitoring_report_id, organization_id),
    CONSTRAINT retraining_comparisons_plan_fk
        FOREIGN KEY (plan_id, organization_id)
        REFERENCES prediction_designs (plan_id, organization_id),
    CONSTRAINT retraining_comparisons_preparation_fk
        FOREIGN KEY (preparation_run_id, organization_id)
        REFERENCES prepared_datasets (preparation_run_id, organization_id),
    CONSTRAINT retraining_comparisons_prediction_fk
        FOREIGN KEY (prediction_batch_job_id, organization_id)
        REFERENCES batch_prediction_jobs (batch_job_id, organization_id),
    CONSTRAINT retraining_comparisons_package_fk
        FOREIGN KEY (incumbent_deployment_id, organization_id)
        REFERENCES model_packages (deployment_id, organization_id),
    CONSTRAINT retraining_comparisons_model_fk
        FOREIGN KEY (incumbent_model_version_id, organization_id)
        REFERENCES model_versions (id, organization_id),
    CONSTRAINT retraining_comparisons_id_organization_uq
        UNIQUE (comparison_id, organization_id),
    CONSTRAINT retraining_comparisons_authorization_uq
        UNIQUE (authorization_id, organization_id),
    CONSTRAINT retraining_comparisons_challenger_uq
        UNIQUE (challenger_id, organization_id),
    CONSTRAINT retraining_comparisons_run_uq
        UNIQUE (execution_run_id, organization_id),
    CONSTRAINT retraining_comparisons_one_per_proposal_uq
        UNIQUE (proposal_id, organization_id),
    CONSTRAINT retraining_comparisons_tenant_idempotency_uq
        UNIQUE (organization_id, project_id, idempotency_key)
);

CREATE INDEX retraining_comparisons_project_time_idx
    ON retraining_candidate_comparisons (
        organization_id,
        project_id,
        created_at DESC
    );

ALTER TABLE retraining_candidate_comparisons ENABLE ROW LEVEL SECURITY;
ALTER TABLE retraining_candidate_comparisons FORCE ROW LEVEL SECURITY;
CREATE POLICY retraining_candidate_comparisons_tenant_select
    ON retraining_candidate_comparisons
    FOR SELECT USING (
        organization_id = NULLIF(
            current_setting('app.current_organization_id', true),
            ''
        )
    );
CREATE POLICY retraining_candidate_comparisons_tenant_insert
    ON retraining_candidate_comparisons
    FOR INSERT WITH CHECK (
        organization_id = NULLIF(
            current_setting('app.current_organization_id', true),
            ''
        )
    );
