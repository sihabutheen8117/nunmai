ALTER TABLE audit_events
    DROP CONSTRAINT audit_events_action_ck,
    ADD CONSTRAINT audit_events_action_ck
        CHECK (action IN (
            'organization.created', 'project.created', 'source.created',
            'source.tested', 'source.discovered', 'snapshot.requested',
            'snapshot.published', 'snapshot.failed', 'plan.validated',
            'approval.requested', 'approval.decided', 'preparation.completed',
            'model.registered', 'model.nominated', 'model.accepted',
            'model.rejected', 'deployment.packaged', 'model.archived',
            'champion.promoted', 'champion.rolled_back'
        ));

ALTER TABLE candidate_acceptance_transitions
    ADD CONSTRAINT candidate_acceptance_transition_organization_uq
        UNIQUE (transition_id, organization_id);

CREATE TABLE model_packages (
    deployment_id TEXT PRIMARY KEY CHECK (deployment_id ~ '^dep_[0-9a-f-]{36}$'),
    organization_id TEXT NOT NULL REFERENCES organizations(id),
    project_id TEXT NOT NULL,
    packaging_run_id TEXT NOT NULL CHECK (packaging_run_id ~ '^run_[0-9a-f-]{36}$'),
    experiment_id TEXT NOT NULL,
    model_version_id TEXT NOT NULL,
    preparation_run_id TEXT NOT NULL,
    acceptance_transition_id TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state = 'package_validated'),
    image_digest TEXT NOT NULL CHECK (image_digest ~ '^sha256:[0-9a-f]{64}$'),
    manifest JSONB NOT NULL,
    manifest_sha256 TEXT NOT NULL CHECK (manifest_sha256 ~ '^[0-9a-f]{64}$'),
    idempotency_key TEXT NOT NULL,
    accepted_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL CHECK (created_at >= accepted_at),
    created_by TEXT NOT NULL CHECK (created_by ~ '^svc_[0-9a-f-]{36}$'),
    schema_version TEXT NOT NULL DEFAULT '1.0.0',
    CONSTRAINT model_packages_project_fk
        FOREIGN KEY (project_id, organization_id)
        REFERENCES projects (id, organization_id),
    CONSTRAINT model_packages_experiment_fk
        FOREIGN KEY (experiment_id, organization_id)
        REFERENCES candidate_experiments (experiment_id, organization_id),
    CONSTRAINT model_packages_model_fk
        FOREIGN KEY (model_version_id, organization_id)
        REFERENCES model_versions (id, organization_id),
    CONSTRAINT model_packages_preparation_fk
        FOREIGN KEY (preparation_run_id, organization_id)
        REFERENCES prepared_datasets (preparation_run_id, organization_id),
    CONSTRAINT model_packages_acceptance_fk
        FOREIGN KEY (acceptance_transition_id, organization_id)
        REFERENCES candidate_acceptance_transitions (transition_id, organization_id),
    CONSTRAINT model_packages_id_organization_uq
        UNIQUE (deployment_id, organization_id),
    CONSTRAINT model_packages_model_uq
        UNIQUE (organization_id, project_id, model_version_id),
    CONSTRAINT model_packages_tenant_idempotency_uq
        UNIQUE (organization_id, project_id, idempotency_key)
);

CREATE INDEX model_packages_project_time_idx
    ON model_packages (organization_id, project_id, created_at DESC);

ALTER TABLE model_packages ENABLE ROW LEVEL SECURITY;
ALTER TABLE model_packages FORCE ROW LEVEL SECURITY;
CREATE POLICY model_packages_tenant_select ON model_packages
    FOR SELECT USING (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
CREATE POLICY model_packages_tenant_insert ON model_packages
    FOR INSERT WITH CHECK (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
