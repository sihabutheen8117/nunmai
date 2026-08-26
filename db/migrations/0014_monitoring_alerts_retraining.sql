ALTER TABLE approval_requests
    DROP CONSTRAINT approval_requests_kind_check,
    ADD CONSTRAINT approval_requests_kind_check
        CHECK (kind IN (
            'data_use', 'prediction_design', 'candidate_acceptance',
            'production_promotion', 'retraining_promotion',
            'retraining_proposal'
        ));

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
            'retraining.proposal_created', 'model.archived',
            'champion.promoted', 'champion.rolled_back'
        ));

ALTER TABLE monitoring_reports
    ADD CONSTRAINT monitoring_reports_id_organization_uq
        UNIQUE (monitoring_report_id, organization_id);

CREATE TABLE monitoring_alert_evaluations (
    evaluation_id TEXT PRIMARY KEY
        CHECK (evaluation_id ~ '^ale_[0-9a-f-]{36}$'),
    organization_id TEXT NOT NULL REFERENCES organizations(id),
    project_id TEXT NOT NULL,
    monitoring_report_id TEXT NOT NULL,
    plan_id TEXT NOT NULL,
    deployment_id TEXT NOT NULL,
    model_version_id TEXT NOT NULL,
    proposal_id TEXT NULL CHECK (
        proposal_id IS NULL OR proposal_id ~ '^rtp_[0-9a-f-]{36}$'
    ),
    approval_id TEXT NULL,
    monitoring_report_sha256 TEXT NOT NULL
        CHECK (monitoring_report_sha256 ~ '^[0-9a-f]{64}$'),
    plan_sha256 TEXT NOT NULL CHECK (plan_sha256 ~ '^[0-9a-f]{64}$'),
    manifest JSONB NOT NULL,
    manifest_sha256 TEXT NOT NULL CHECK (manifest_sha256 ~ '^[0-9a-f]{64}$'),
    idempotency_key TEXT NOT NULL,
    evaluated_at TIMESTAMPTZ NOT NULL,
    requested_by TEXT NOT NULL CHECK (requested_by ~ '^(usr|svc)_[0-9a-f-]{36}$'),
    created_by TEXT NOT NULL CHECK (created_by ~ '^svc_[0-9a-f-]{36}$'),
    schema_version TEXT NOT NULL DEFAULT '1.0.0',
    CONSTRAINT monitoring_alerts_project_fk
        FOREIGN KEY (project_id, organization_id)
        REFERENCES projects (id, organization_id),
    CONSTRAINT monitoring_alerts_report_fk
        FOREIGN KEY (monitoring_report_id, organization_id)
        REFERENCES monitoring_reports (monitoring_report_id, organization_id),
    CONSTRAINT monitoring_alerts_plan_fk
        FOREIGN KEY (plan_id, organization_id)
        REFERENCES prediction_designs (plan_id, organization_id),
    CONSTRAINT monitoring_alerts_package_fk
        FOREIGN KEY (deployment_id, organization_id)
        REFERENCES model_packages (deployment_id, organization_id),
    CONSTRAINT monitoring_alerts_model_fk
        FOREIGN KEY (model_version_id, organization_id)
        REFERENCES model_versions (id, organization_id),
    CONSTRAINT monitoring_alerts_approval_fk
        FOREIGN KEY (approval_id, organization_id)
        REFERENCES approval_requests (id, organization_id),
    CONSTRAINT monitoring_alerts_proposal_approval_pair_ck
        CHECK ((proposal_id IS NULL) = (approval_id IS NULL)),
    CONSTRAINT monitoring_alerts_id_organization_uq
        UNIQUE (evaluation_id, organization_id),
    CONSTRAINT monitoring_alerts_one_per_report_uq
        UNIQUE (organization_id, project_id, monitoring_report_id),
    CONSTRAINT monitoring_alerts_tenant_idempotency_uq
        UNIQUE (organization_id, project_id, idempotency_key)
);

CREATE INDEX monitoring_alerts_project_time_idx
    ON monitoring_alert_evaluations (
        organization_id,
        project_id,
        evaluated_at DESC
    );

ALTER TABLE monitoring_alert_evaluations ENABLE ROW LEVEL SECURITY;
ALTER TABLE monitoring_alert_evaluations FORCE ROW LEVEL SECURITY;
CREATE POLICY monitoring_alert_evaluations_tenant_select
    ON monitoring_alert_evaluations
    FOR SELECT USING (
        organization_id = NULLIF(
            current_setting('app.current_organization_id', true),
            ''
        )
    );
CREATE POLICY monitoring_alert_evaluations_tenant_insert
    ON monitoring_alert_evaluations
    FOR INSERT WITH CHECK (
        organization_id = NULLIF(
            current_setting('app.current_organization_id', true),
            ''
        )
    );
