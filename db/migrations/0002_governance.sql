ALTER TABLE projects
    ADD CONSTRAINT projects_id_organization_uq UNIQUE (id, organization_id);

ALTER TABLE audit_events
    ADD COLUMN resource_evidence_sha256 TEXT,
    ADD COLUMN outcome TEXT NOT NULL DEFAULT 'success',
    ADD COLUMN reason_code TEXT,
    ADD COLUMN policy_version TEXT,
    ADD COLUMN previous_event_id TEXT,
    ADD COLUMN payload_sha256 TEXT;

UPDATE audit_events
SET payload_sha256 = repeat('0', 64),
    reason_code = COALESCE(reason_code, 'legacy_unhashed')
WHERE payload_sha256 IS NULL;

ALTER TABLE audit_events
    ALTER COLUMN payload_sha256 SET NOT NULL,
    ALTER COLUMN outcome DROP DEFAULT,
    ADD CONSTRAINT audit_events_payload_sha256_ck
        CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
    ADD CONSTRAINT audit_events_resource_evidence_sha256_ck
        CHECK (
            resource_evidence_sha256 IS NULL
            OR resource_evidence_sha256 ~ '^[0-9a-f]{64}$'
        ),
    ADD CONSTRAINT audit_events_outcome_ck
        CHECK (outcome IN ('success', 'denied', 'failure')),
    ADD CONSTRAINT audit_events_action_ck
        CHECK (action IN (
            'organization.created', 'project.created', 'source.created',
            'source.tested', 'source.discovered', 'snapshot.requested',
            'snapshot.published', 'snapshot.failed', 'plan.validated',
            'approval.requested', 'approval.decided', 'model.registered',
            'model.nominated', 'model.accepted', 'model.rejected',
            'model.archived', 'champion.promoted', 'champion.rolled_back'
        )),
    ADD CONSTRAINT audit_events_id_organization_uq UNIQUE (id, organization_id),
    ADD CONSTRAINT audit_events_previous_fk
        FOREIGN KEY (previous_event_id, organization_id)
        REFERENCES audit_events (id, organization_id);

DROP POLICY audit_events_tenant_isolation ON audit_events;
CREATE POLICY audit_events_tenant_select ON audit_events
    FOR SELECT USING (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
CREATE POLICY audit_events_tenant_insert ON audit_events
    FOR INSERT WITH CHECK (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );

CREATE TABLE approval_requests (
    id TEXT PRIMARY KEY CHECK (id ~ '^apr_[0-9a-f-]{36}$'),
    organization_id TEXT NOT NULL REFERENCES organizations(id),
    project_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN (
        'data_use', 'prediction_design', 'candidate_acceptance',
        'production_promotion', 'retraining_promotion'
    )),
    subject_type TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    request_fingerprint TEXT NOT NULL CHECK (request_fingerprint ~ '^[0-9a-f]{64}$'),
    evidence JSONB NOT NULL,
    policy_snapshot JSONB NOT NULL,
    requested_by TEXT NOT NULL,
    requested_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL CHECK (expires_at > requested_at),
    correlation_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    schema_version TEXT NOT NULL DEFAULT '1.0.0',
    CONSTRAINT approval_requests_project_fk
        FOREIGN KEY (project_id, organization_id)
        REFERENCES projects (id, organization_id),
    CONSTRAINT approval_requests_id_organization_uq UNIQUE (id, organization_id),
    CONSTRAINT approval_requests_tenant_idempotency_uq
        UNIQUE (organization_id, idempotency_key)
);

CREATE TABLE approval_decisions (
    id TEXT PRIMARY KEY CHECK (id ~ '^apd_[0-9a-f-]{36}$'),
    approval_id TEXT NOT NULL,
    organization_id TEXT NOT NULL REFERENCES organizations(id),
    project_id TEXT NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('approve', 'reject')),
    decided_by TEXT NOT NULL,
    actor_roles TEXT[] NOT NULL CHECK (cardinality(actor_roles) > 0),
    decided_at TIMESTAMPTZ NOT NULL,
    rationale TEXT NOT NULL CHECK (length(btrim(rationale)) >= 10),
    request_fingerprint TEXT NOT NULL CHECK (request_fingerprint ~ '^[0-9a-f]{64}$'),
    correlation_id TEXT NOT NULL,
    schema_version TEXT NOT NULL DEFAULT '1.0.0',
    CONSTRAINT approval_decisions_request_fk
        FOREIGN KEY (approval_id, organization_id)
        REFERENCES approval_requests (id, organization_id),
    CONSTRAINT approval_decisions_actor_uq UNIQUE (approval_id, decided_by)
);

CREATE TABLE model_versions (
    id TEXT PRIMARY KEY CHECK (id ~ '^mdl_[0-9a-f-]{36}$'),
    organization_id TEXT NOT NULL REFERENCES organizations(id),
    project_id TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN (
        'registered', 'candidate', 'accepted', 'rejected', 'archived'
    )),
    model_manifest_sha256 TEXT NOT NULL CHECK (model_manifest_sha256 ~ '^[0-9a-f]{64}$'),
    created_at TIMESTAMPTZ NOT NULL,
    created_by TEXT NOT NULL,
    schema_version TEXT NOT NULL DEFAULT '1.0.0',
    CONSTRAINT model_versions_project_fk
        FOREIGN KEY (project_id, organization_id)
        REFERENCES projects (id, organization_id),
    CONSTRAINT model_versions_id_organization_uq UNIQUE (id, organization_id)
);

CREATE TABLE model_aliases (
    organization_id TEXT NOT NULL REFERENCES organizations(id),
    project_id TEXT NOT NULL,
    alias TEXT NOT NULL CHECK (alias IN ('candidate', 'champion')),
    model_version_id TEXT NOT NULL,
    revision BIGINT NOT NULL DEFAULT 1 CHECK (revision > 0),
    updated_at TIMESTAMPTZ NOT NULL,
    updated_by TEXT NOT NULL,
    schema_version TEXT NOT NULL DEFAULT '1.0.0',
    PRIMARY KEY (organization_id, project_id, alias),
    CONSTRAINT model_aliases_project_fk
        FOREIGN KEY (project_id, organization_id)
        REFERENCES projects (id, organization_id),
    CONSTRAINT model_aliases_model_fk
        FOREIGN KEY (model_version_id, organization_id)
        REFERENCES model_versions (id, organization_id)
);

CREATE TABLE promotion_events (
    id TEXT PRIMARY KEY CHECK (id ~ '^pmt_[0-9a-f-]{36}$'),
    organization_id TEXT NOT NULL REFERENCES organizations(id),
    project_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('promote', 'rollback')),
    previous_model_version_id TEXT,
    champion_model_version_id TEXT NOT NULL,
    approval_id TEXT NOT NULL,
    gates JSONB NOT NULL,
    changed_by TEXT NOT NULL,
    changed_at TIMESTAMPTZ NOT NULL,
    correlation_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    schema_version TEXT NOT NULL DEFAULT '1.0.0',
    CONSTRAINT promotion_events_project_fk
        FOREIGN KEY (project_id, organization_id)
        REFERENCES projects (id, organization_id),
    CONSTRAINT promotion_events_previous_model_fk
        FOREIGN KEY (previous_model_version_id, organization_id)
        REFERENCES model_versions (id, organization_id),
    CONSTRAINT promotion_events_champion_model_fk
        FOREIGN KEY (champion_model_version_id, organization_id)
        REFERENCES model_versions (id, organization_id),
    CONSTRAINT promotion_events_approval_fk
        FOREIGN KEY (approval_id, organization_id)
        REFERENCES approval_requests (id, organization_id),
    CONSTRAINT promotion_events_tenant_idempotency_uq
        UNIQUE (organization_id, idempotency_key)
);

CREATE INDEX approval_requests_project_time_idx
    ON approval_requests (organization_id, project_id, requested_at DESC);
CREATE INDEX approval_decisions_request_time_idx
    ON approval_decisions (organization_id, approval_id, decided_at);
CREATE INDEX model_versions_project_time_idx
    ON model_versions (organization_id, project_id, created_at DESC);
CREATE INDEX promotion_events_project_time_idx
    ON promotion_events (organization_id, project_id, changed_at DESC);

ALTER TABLE approval_requests ENABLE ROW LEVEL SECURITY;
ALTER TABLE approval_requests FORCE ROW LEVEL SECURITY;
CREATE POLICY approval_requests_tenant_select ON approval_requests
    FOR SELECT USING (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
CREATE POLICY approval_requests_tenant_insert ON approval_requests
    FOR INSERT WITH CHECK (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );

ALTER TABLE approval_decisions ENABLE ROW LEVEL SECURITY;
ALTER TABLE approval_decisions FORCE ROW LEVEL SECURITY;
CREATE POLICY approval_decisions_tenant_select ON approval_decisions
    FOR SELECT USING (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
CREATE POLICY approval_decisions_tenant_insert ON approval_decisions
    FOR INSERT WITH CHECK (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );

ALTER TABLE model_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE model_versions FORCE ROW LEVEL SECURITY;
CREATE POLICY model_versions_tenant_select ON model_versions
    FOR SELECT USING (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
CREATE POLICY model_versions_tenant_insert ON model_versions
    FOR INSERT WITH CHECK (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
CREATE POLICY model_versions_tenant_update ON model_versions
    FOR UPDATE
    USING (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    )
    WITH CHECK (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );

ALTER TABLE model_aliases ENABLE ROW LEVEL SECURITY;
ALTER TABLE model_aliases FORCE ROW LEVEL SECURITY;
CREATE POLICY model_aliases_tenant_select ON model_aliases
    FOR SELECT USING (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
CREATE POLICY model_aliases_tenant_insert ON model_aliases
    FOR INSERT WITH CHECK (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
CREATE POLICY model_aliases_tenant_update ON model_aliases
    FOR UPDATE
    USING (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    )
    WITH CHECK (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );

ALTER TABLE promotion_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE promotion_events FORCE ROW LEVEL SECURITY;
CREATE POLICY promotion_events_tenant_select ON promotion_events
    FOR SELECT USING (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
CREATE POLICY promotion_events_tenant_insert ON promotion_events
    FOR INSERT WITH CHECK (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
