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
            'prediction.batch_completed', 'model.archived',
            'champion.promoted', 'champion.rolled_back'
        ));

CREATE TABLE batch_prediction_submissions (
    batch_job_id TEXT PRIMARY KEY CHECK (batch_job_id ~ '^run_[0-9a-f-]{36}$'),
    organization_id TEXT NOT NULL REFERENCES organizations(id),
    project_id TEXT NOT NULL,
    deployment_id TEXT NOT NULL,
    model_version_id TEXT NOT NULL,
    package_manifest_sha256 TEXT NOT NULL
        CHECK (package_manifest_sha256 ~ '^[0-9a-f]{64}$'),
    input_sha256 TEXT NOT NULL CHECK (input_sha256 ~ '^[0-9a-f]{64}$'),
    submission JSONB NOT NULL,
    submission_sha256 TEXT NOT NULL CHECK (submission_sha256 ~ '^[0-9a-f]{64}$'),
    idempotency_key TEXT NOT NULL,
    submitted_at TIMESTAMPTZ NOT NULL,
    requested_by TEXT NOT NULL CHECK (requested_by ~ '^(usr|svc)_[0-9a-f-]{36}$'),
    schema_version TEXT NOT NULL DEFAULT '1.0.0',
    CONSTRAINT batch_prediction_submissions_project_fk
        FOREIGN KEY (project_id, organization_id)
        REFERENCES projects (id, organization_id),
    CONSTRAINT batch_prediction_submissions_package_fk
        FOREIGN KEY (deployment_id, organization_id)
        REFERENCES model_packages (deployment_id, organization_id),
    CONSTRAINT batch_prediction_submissions_model_fk
        FOREIGN KEY (model_version_id, organization_id)
        REFERENCES model_versions (id, organization_id),
    CONSTRAINT batch_prediction_submissions_scope_uq
        UNIQUE (batch_job_id, organization_id, project_id),
    CONSTRAINT batch_prediction_submissions_tenant_idempotency_uq
        UNIQUE (organization_id, project_id, idempotency_key)
);

CREATE INDEX batch_prediction_submissions_project_time_idx
    ON batch_prediction_submissions (
        organization_id, project_id, submitted_at DESC
    );

CREATE TABLE batch_prediction_attempt_transitions (
    transition_id TEXT PRIMARY KEY CHECK (transition_id ~ '^trn_[0-9a-f-]{36}$'),
    organization_id TEXT NOT NULL REFERENCES organizations(id),
    project_id TEXT NOT NULL,
    batch_job_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL CHECK (attempt_id ~ '^tsk_[0-9a-f-]{36}$'),
    attempt_number SMALLINT NOT NULL CHECK (attempt_number BETWEEN 1 AND 3),
    sequence SMALLINT NOT NULL CHECK (sequence BETWEEN 1 AND 8),
    state TEXT NOT NULL CHECK (state IN (
        'submitted', 'queued', 'running', 'cancellation_requested',
        'succeeded', 'failed', 'cancelled'
    )),
    orchestrator_run_id TEXT,
    failure_code TEXT,
    occurred_at TIMESTAMPTZ NOT NULL,
    transition JSONB NOT NULL,
    transition_sha256 TEXT NOT NULL CHECK (transition_sha256 ~ '^[0-9a-f]{64}$'),
    schema_version TEXT NOT NULL DEFAULT '1.0.0',
    CONSTRAINT batch_prediction_attempts_submission_fk
        FOREIGN KEY (batch_job_id, organization_id, project_id)
        REFERENCES batch_prediction_submissions (
            batch_job_id, organization_id, project_id
        ),
    CONSTRAINT batch_prediction_attempts_sequence_shape_ck
        CHECK (
            (sequence = 1 AND state = 'submitted')
            OR (sequence > 1 AND state <> 'submitted')
        ),
    CONSTRAINT batch_prediction_attempts_failure_shape_ck
        CHECK ((state = 'failed') = (failure_code IS NOT NULL)),
    CONSTRAINT batch_prediction_attempts_queue_shape_ck
        CHECK (state <> 'queued' OR orchestrator_run_id IS NOT NULL),
    CONSTRAINT batch_prediction_attempts_job_sequence_uq
        UNIQUE (organization_id, project_id, batch_job_id, attempt_number, sequence),
    CONSTRAINT batch_prediction_attempts_identity_sequence_uq
        UNIQUE (organization_id, attempt_id, sequence)
);

CREATE INDEX batch_prediction_attempts_job_time_idx
    ON batch_prediction_attempt_transitions (
        organization_id, project_id, batch_job_id, attempt_number, sequence
    );

ALTER TABLE batch_prediction_submissions ENABLE ROW LEVEL SECURITY;
ALTER TABLE batch_prediction_submissions FORCE ROW LEVEL SECURITY;
CREATE POLICY batch_prediction_submissions_tenant_select
    ON batch_prediction_submissions FOR SELECT USING (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
CREATE POLICY batch_prediction_submissions_tenant_insert
    ON batch_prediction_submissions FOR INSERT WITH CHECK (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );

ALTER TABLE batch_prediction_attempt_transitions ENABLE ROW LEVEL SECURITY;
ALTER TABLE batch_prediction_attempt_transitions FORCE ROW LEVEL SECURITY;
CREATE POLICY batch_prediction_attempt_transitions_tenant_select
    ON batch_prediction_attempt_transitions FOR SELECT USING (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
CREATE POLICY batch_prediction_attempt_transitions_tenant_insert
    ON batch_prediction_attempt_transitions FOR INSERT WITH CHECK (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
