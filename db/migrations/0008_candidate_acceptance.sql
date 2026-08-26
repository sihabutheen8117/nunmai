ALTER TABLE approval_decisions
    ADD CONSTRAINT approval_decisions_id_organization_uq
        UNIQUE (id, organization_id);

CREATE TABLE candidate_acceptance_transitions (
    transition_id TEXT PRIMARY KEY CHECK (transition_id ~ '^mst_[0-9a-f-]{36}$'),
    organization_id TEXT NOT NULL REFERENCES organizations(id),
    project_id TEXT NOT NULL,
    experiment_id TEXT NOT NULL,
    model_version_id TEXT NOT NULL,
    approval_id TEXT NOT NULL,
    candidate_manifest_sha256 TEXT NOT NULL
        CHECK (candidate_manifest_sha256 ~ '^[0-9a-f]{64}$'),
    approval_request_sha256 TEXT NOT NULL
        CHECK (approval_request_sha256 ~ '^[0-9a-f]{64}$'),
    action TEXT NOT NULL CHECK (action IN ('accept', 'reject')),
    from_state TEXT NOT NULL CHECK (from_state = 'candidate'),
    to_state TEXT NOT NULL CHECK (to_state IN ('accepted', 'rejected')),
    triggering_decision_id TEXT NOT NULL,
    qualifying_decision_ids TEXT[] NOT NULL
        CHECK (cardinality(qualifying_decision_ids) > 0),
    transitioned_at TIMESTAMPTZ NOT NULL,
    transitioned_by TEXT NOT NULL,
    correlation_id TEXT NOT NULL,
    transition JSONB NOT NULL,
    transition_sha256 TEXT NOT NULL CHECK (transition_sha256 ~ '^[0-9a-f]{64}$'),
    schema_version TEXT NOT NULL DEFAULT '1.0.0',
    CONSTRAINT candidate_acceptance_project_fk
        FOREIGN KEY (project_id, organization_id)
        REFERENCES projects (id, organization_id),
    CONSTRAINT candidate_acceptance_experiment_fk
        FOREIGN KEY (experiment_id, organization_id)
        REFERENCES candidate_experiments (experiment_id, organization_id),
    CONSTRAINT candidate_acceptance_model_fk
        FOREIGN KEY (model_version_id, organization_id)
        REFERENCES model_versions (id, organization_id),
    CONSTRAINT candidate_acceptance_approval_fk
        FOREIGN KEY (approval_id, organization_id)
        REFERENCES approval_requests (id, organization_id),
    CONSTRAINT candidate_acceptance_trigger_fk
        FOREIGN KEY (triggering_decision_id, organization_id)
        REFERENCES approval_decisions (id, organization_id),
    CONSTRAINT candidate_acceptance_model_uq
        UNIQUE (organization_id, project_id, model_version_id),
    CONSTRAINT candidate_acceptance_action_shape_ck
        CHECK (
            (action = 'accept' AND to_state = 'accepted')
            OR (action = 'reject' AND to_state = 'rejected')
        )
);

CREATE INDEX candidate_acceptance_project_time_idx
    ON candidate_acceptance_transitions (
        organization_id, project_id, transitioned_at DESC
    );

ALTER TABLE candidate_acceptance_transitions ENABLE ROW LEVEL SECURITY;
ALTER TABLE candidate_acceptance_transitions FORCE ROW LEVEL SECURITY;
CREATE POLICY candidate_acceptance_transitions_tenant_select
    ON candidate_acceptance_transitions
    FOR SELECT USING (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
CREATE POLICY candidate_acceptance_transitions_tenant_insert
    ON candidate_acceptance_transitions
    FOR INSERT WITH CHECK (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
