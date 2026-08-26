CREATE TABLE retrained_challenger_candidates (
    candidate_id TEXT PRIMARY KEY CHECK (candidate_id ~ '^rcc_[0-9a-f-]{36}$'),
    organization_id TEXT NOT NULL REFERENCES organizations(id),
    project_id TEXT NOT NULL,
    comparison_id TEXT NOT NULL,
    challenger_id TEXT NOT NULL CHECK (challenger_id ~ '^chl_[0-9a-f-]{36}$'),
    proposal_id TEXT NOT NULL CHECK (proposal_id ~ '^rtp_[0-9a-f-]{36}$'),
    model_version_id TEXT NOT NULL,
    approval_id TEXT NOT NULL,
    manifest JSONB NOT NULL,
    manifest_sha256 TEXT NOT NULL CHECK (manifest_sha256 ~ '^[0-9a-f]{64}$'),
    comparison_sha256 TEXT NOT NULL CHECK (comparison_sha256 ~ '^[0-9a-f]{64}$'),
    model_artifact_sha256 TEXT NOT NULL
        CHECK (model_artifact_sha256 ~ '^[0-9a-f]{64}$'),
    idempotency_key TEXT NOT NULL,
    requested_at TIMESTAMPTZ NOT NULL,
    requested_by TEXT NOT NULL CHECK (requested_by ~ '^usr_[0-9a-f-]{36}$'),
    created_at TIMESTAMPTZ NOT NULL CHECK (created_at >= requested_at),
    created_by TEXT NOT NULL CHECK (created_by ~ '^svc_[0-9a-f-]{36}$'),
    schema_version TEXT NOT NULL DEFAULT '1.0.0',
    CONSTRAINT retrained_candidates_project_fk
        FOREIGN KEY (project_id, organization_id)
        REFERENCES projects (id, organization_id),
    CONSTRAINT retrained_candidates_comparison_fk
        FOREIGN KEY (comparison_id, organization_id)
        REFERENCES retraining_candidate_comparisons (comparison_id, organization_id),
    CONSTRAINT retrained_candidates_model_fk
        FOREIGN KEY (model_version_id, organization_id)
        REFERENCES model_versions (id, organization_id),
    CONSTRAINT retrained_candidates_approval_fk
        FOREIGN KEY (approval_id, organization_id)
        REFERENCES approval_requests (id, organization_id),
    CONSTRAINT retrained_candidates_id_organization_uq
        UNIQUE (candidate_id, organization_id),
    CONSTRAINT retrained_candidates_comparison_uq
        UNIQUE (comparison_id, organization_id),
    CONSTRAINT retrained_candidates_model_uq
        UNIQUE (model_version_id, organization_id),
    CONSTRAINT retrained_candidates_approval_uq
        UNIQUE (approval_id, organization_id),
    CONSTRAINT retrained_candidates_tenant_idempotency_uq
        UNIQUE (organization_id, project_id, idempotency_key)
);

CREATE INDEX retrained_candidates_project_time_idx
    ON retrained_challenger_candidates (
        organization_id, project_id, created_at DESC
    );

ALTER TABLE retrained_challenger_candidates ENABLE ROW LEVEL SECURITY;
ALTER TABLE retrained_challenger_candidates FORCE ROW LEVEL SECURITY;
CREATE POLICY retrained_challenger_candidates_tenant_select
    ON retrained_challenger_candidates
    FOR SELECT USING (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
CREATE POLICY retrained_challenger_candidates_tenant_insert
    ON retrained_challenger_candidates
    FOR INSERT WITH CHECK (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );

CREATE TABLE retrained_candidate_acceptance_transitions (
    transition_id TEXT PRIMARY KEY CHECK (transition_id ~ '^mst_[0-9a-f-]{36}$'),
    organization_id TEXT NOT NULL REFERENCES organizations(id),
    project_id TEXT NOT NULL,
    candidate_id TEXT NOT NULL,
    comparison_id TEXT NOT NULL,
    model_version_id TEXT NOT NULL,
    approval_id TEXT NOT NULL,
    candidate_manifest_sha256 TEXT NOT NULL
        CHECK (candidate_manifest_sha256 ~ '^[0-9a-f]{64}$'),
    comparison_sha256 TEXT NOT NULL CHECK (comparison_sha256 ~ '^[0-9a-f]{64}$'),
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
    CONSTRAINT retrained_acceptance_project_fk
        FOREIGN KEY (project_id, organization_id)
        REFERENCES projects (id, organization_id),
    CONSTRAINT retrained_acceptance_candidate_fk
        FOREIGN KEY (candidate_id, organization_id)
        REFERENCES retrained_challenger_candidates (candidate_id, organization_id),
    CONSTRAINT retrained_acceptance_comparison_fk
        FOREIGN KEY (comparison_id, organization_id)
        REFERENCES retraining_candidate_comparisons (comparison_id, organization_id),
    CONSTRAINT retrained_acceptance_model_fk
        FOREIGN KEY (model_version_id, organization_id)
        REFERENCES model_versions (id, organization_id),
    CONSTRAINT retrained_acceptance_approval_fk
        FOREIGN KEY (approval_id, organization_id)
        REFERENCES approval_requests (id, organization_id),
    CONSTRAINT retrained_acceptance_trigger_fk
        FOREIGN KEY (triggering_decision_id, organization_id)
        REFERENCES approval_decisions (id, organization_id),
    CONSTRAINT retrained_acceptance_model_uq
        UNIQUE (organization_id, project_id, model_version_id),
    CONSTRAINT retrained_acceptance_action_shape_ck
        CHECK (
            (action = 'accept' AND to_state = 'accepted')
            OR (action = 'reject' AND to_state = 'rejected')
        )
);

CREATE INDEX retrained_acceptance_project_time_idx
    ON retrained_candidate_acceptance_transitions (
        organization_id, project_id, transitioned_at DESC
    );

ALTER TABLE retrained_candidate_acceptance_transitions ENABLE ROW LEVEL SECURITY;
ALTER TABLE retrained_candidate_acceptance_transitions FORCE ROW LEVEL SECURITY;
CREATE POLICY retrained_candidate_acceptance_transitions_tenant_select
    ON retrained_candidate_acceptance_transitions
    FOR SELECT USING (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
CREATE POLICY retrained_candidate_acceptance_transitions_tenant_insert
    ON retrained_candidate_acceptance_transitions
    FOR INSERT WITH CHECK (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );

GRANT SELECT, INSERT ON TABLE retrained_challenger_candidates TO nunmai_app;
GRANT SELECT, INSERT ON TABLE retrained_candidate_acceptance_transitions TO nunmai_app;
