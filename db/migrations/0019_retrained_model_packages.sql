ALTER TABLE retrained_candidate_acceptance_transitions
    ADD CONSTRAINT retrained_acceptance_transition_organization_uq
        UNIQUE (transition_id, organization_id);

CREATE TABLE retrained_model_packages (
    deployment_id TEXT PRIMARY KEY CHECK (deployment_id ~ '^dep_[0-9a-f-]{36}$'),
    organization_id TEXT NOT NULL REFERENCES organizations(id),
    project_id TEXT NOT NULL,
    packaging_run_id TEXT NOT NULL CHECK (packaging_run_id ~ '^run_[0-9a-f-]{36}$'),
    candidate_id TEXT NOT NULL,
    comparison_id TEXT NOT NULL,
    challenger_id TEXT NOT NULL CHECK (challenger_id ~ '^chl_[0-9a-f-]{36}$'),
    proposal_id TEXT NOT NULL CHECK (proposal_id ~ '^rtp_[0-9a-f-]{36}$'),
    model_version_id TEXT NOT NULL,
    preparation_run_id TEXT NOT NULL,
    acceptance_transition_id TEXT NOT NULL,
    incumbent_deployment_id TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state = 'package_validated'),
    image_digest TEXT NOT NULL CHECK (image_digest ~ '^sha256:[0-9a-f]{64}$'),
    source_model_sha256 TEXT NOT NULL CHECK (source_model_sha256 ~ '^[0-9a-f]{64}$'),
    manifest JSONB NOT NULL,
    manifest_sha256 TEXT NOT NULL CHECK (manifest_sha256 ~ '^[0-9a-f]{64}$'),
    idempotency_key TEXT NOT NULL,
    accepted_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL CHECK (created_at >= accepted_at),
    created_by TEXT NOT NULL CHECK (created_by ~ '^svc_[0-9a-f-]{36}$'),
    schema_version TEXT NOT NULL DEFAULT '1.0.0',
    CONSTRAINT retrained_packages_project_fk
        FOREIGN KEY (project_id, organization_id)
        REFERENCES projects (id, organization_id),
    CONSTRAINT retrained_packages_candidate_fk
        FOREIGN KEY (candidate_id, organization_id)
        REFERENCES retrained_challenger_candidates (candidate_id, organization_id),
    CONSTRAINT retrained_packages_comparison_fk
        FOREIGN KEY (comparison_id, organization_id)
        REFERENCES retraining_candidate_comparisons (comparison_id, organization_id),
    CONSTRAINT retrained_packages_model_fk
        FOREIGN KEY (model_version_id, organization_id)
        REFERENCES model_versions (id, organization_id),
    CONSTRAINT retrained_packages_preparation_fk
        FOREIGN KEY (preparation_run_id, organization_id)
        REFERENCES prepared_datasets (preparation_run_id, organization_id),
    CONSTRAINT retrained_packages_acceptance_fk
        FOREIGN KEY (acceptance_transition_id, organization_id)
        REFERENCES retrained_candidate_acceptance_transitions (
            transition_id, organization_id
        ),
    CONSTRAINT retrained_packages_incumbent_fk
        FOREIGN KEY (incumbent_deployment_id, organization_id)
        REFERENCES model_packages (deployment_id, organization_id),
    CONSTRAINT retrained_packages_id_organization_uq
        UNIQUE (deployment_id, organization_id),
    CONSTRAINT retrained_packages_model_uq
        UNIQUE (organization_id, project_id, model_version_id),
    CONSTRAINT retrained_packages_candidate_uq
        UNIQUE (candidate_id, organization_id),
    CONSTRAINT retrained_packages_tenant_idempotency_uq
        UNIQUE (organization_id, project_id, idempotency_key)
);

CREATE INDEX retrained_model_packages_project_time_idx
    ON retrained_model_packages (
        organization_id, project_id, created_at DESC
    );

ALTER TABLE retrained_model_packages ENABLE ROW LEVEL SECURITY;
ALTER TABLE retrained_model_packages FORCE ROW LEVEL SECURITY;
CREATE POLICY retrained_model_packages_tenant_select
    ON retrained_model_packages
    FOR SELECT USING (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
CREATE POLICY retrained_model_packages_tenant_insert
    ON retrained_model_packages
    FOR INSERT WITH CHECK (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );

GRANT SELECT, INSERT ON TABLE retrained_model_packages TO nunmai_app;
