CREATE TABLE baseline_experiments (
    experiment_id TEXT PRIMARY KEY CHECK (experiment_id ~ '^exp_[0-9a-f-]{36}$'),
    organization_id TEXT NOT NULL REFERENCES organizations(id),
    project_id TEXT NOT NULL,
    training_run_id TEXT NOT NULL CHECK (training_run_id ~ '^run_[0-9a-f-]{36}$'),
    preparation_run_id TEXT NOT NULL,
    plan_id TEXT NOT NULL,
    model_version_id TEXT NOT NULL,
    manifest JSONB NOT NULL,
    manifest_sha256 TEXT NOT NULL CHECK (manifest_sha256 ~ '^[0-9a-f]{64}$'),
    idempotency_key TEXT NOT NULL,
    authorized_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL CHECK (created_at >= authorized_at),
    created_by TEXT NOT NULL,
    schema_version TEXT NOT NULL DEFAULT '1.0.0',
    CONSTRAINT baseline_experiments_project_fk
        FOREIGN KEY (project_id, organization_id)
        REFERENCES projects (id, organization_id),
    CONSTRAINT baseline_experiments_prepared_fk
        FOREIGN KEY (preparation_run_id, organization_id)
        REFERENCES prepared_datasets (preparation_run_id, organization_id),
    CONSTRAINT baseline_experiments_plan_fk
        FOREIGN KEY (plan_id, organization_id)
        REFERENCES prediction_designs (plan_id, organization_id),
    CONSTRAINT baseline_experiments_model_fk
        FOREIGN KEY (model_version_id, organization_id)
        REFERENCES model_versions (id, organization_id),
    CONSTRAINT baseline_experiments_id_organization_uq
        UNIQUE (experiment_id, organization_id),
    CONSTRAINT baseline_experiments_preparation_uq
        UNIQUE (organization_id, preparation_run_id),
    CONSTRAINT baseline_experiments_tenant_idempotency_uq
        UNIQUE (organization_id, project_id, idempotency_key)
);

CREATE INDEX baseline_experiments_project_time_idx
    ON baseline_experiments (organization_id, project_id, created_at DESC);

ALTER TABLE baseline_experiments ENABLE ROW LEVEL SECURITY;
ALTER TABLE baseline_experiments FORCE ROW LEVEL SECURITY;
CREATE POLICY baseline_experiments_tenant_select ON baseline_experiments
    FOR SELECT USING (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
CREATE POLICY baseline_experiments_tenant_insert ON baseline_experiments
    FOR INSERT WITH CHECK (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
