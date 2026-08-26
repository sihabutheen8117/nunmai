ALTER TABLE audit_events
    DROP CONSTRAINT audit_events_action_ck,
    ADD CONSTRAINT audit_events_action_ck
        CHECK (action IN (
            'organization.created', 'project.created', 'source.created',
            'source.tested', 'source.discovered', 'snapshot.requested',
            'snapshot.published', 'snapshot.failed', 'plan.validated',
            'approval.requested', 'approval.decided', 'preparation.completed',
            'model.registered', 'model.nominated', 'model.accepted',
            'model.rejected', 'model.archived', 'champion.promoted',
            'champion.rolled_back'
        ));

CREATE TABLE prepared_datasets (
    preparation_run_id TEXT PRIMARY KEY CHECK (preparation_run_id ~ '^run_[0-9a-f-]{36}$'),
    organization_id TEXT NOT NULL REFERENCES organizations(id),
    project_id TEXT NOT NULL,
    plan_id TEXT NOT NULL,
    dataset_version_id TEXT NOT NULL,
    approval_id TEXT NOT NULL,
    manifest JSONB NOT NULL,
    manifest_sha256 TEXT NOT NULL CHECK (manifest_sha256 ~ '^[0-9a-f]{64}$'),
    idempotency_key TEXT NOT NULL,
    authorized_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL CHECK (created_at >= authorized_at),
    created_by TEXT NOT NULL,
    schema_version TEXT NOT NULL DEFAULT '1.0.0',
    CONSTRAINT prepared_datasets_project_fk
        FOREIGN KEY (project_id, organization_id)
        REFERENCES projects (id, organization_id),
    CONSTRAINT prepared_datasets_plan_fk
        FOREIGN KEY (plan_id, organization_id)
        REFERENCES prediction_designs (plan_id, organization_id),
    CONSTRAINT prepared_datasets_snapshot_fk
        FOREIGN KEY (dataset_version_id, organization_id)
        REFERENCES snapshot_profiles (dataset_version_id, organization_id),
    CONSTRAINT prepared_datasets_approval_fk
        FOREIGN KEY (approval_id, organization_id)
        REFERENCES approval_requests (id, organization_id),
    CONSTRAINT prepared_datasets_id_organization_uq
        UNIQUE (preparation_run_id, organization_id),
    CONSTRAINT prepared_datasets_tenant_idempotency_uq
        UNIQUE (organization_id, project_id, idempotency_key)
);

CREATE INDEX prepared_datasets_project_time_idx
    ON prepared_datasets (organization_id, project_id, created_at DESC);

ALTER TABLE prepared_datasets ENABLE ROW LEVEL SECURITY;
ALTER TABLE prepared_datasets FORCE ROW LEVEL SECURITY;
CREATE POLICY prepared_datasets_tenant_select ON prepared_datasets
    FOR SELECT USING (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
CREATE POLICY prepared_datasets_tenant_insert ON prepared_datasets
    FOR INSERT WITH CHECK (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
