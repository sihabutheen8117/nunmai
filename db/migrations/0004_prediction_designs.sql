CREATE TABLE prediction_designs (
    plan_id TEXT PRIMARY KEY CHECK (plan_id ~ '^pln_[0-9a-f-]{36}$'),
    organization_id TEXT NOT NULL REFERENCES organizations(id),
    project_id TEXT NOT NULL,
    dataset_version_id TEXT NOT NULL,
    profile_id TEXT NOT NULL CHECK (profile_id ~ '^pro_[0-9a-f-]{36}$'),
    approval_id TEXT NOT NULL,
    proposal JSONB NOT NULL,
    request_fingerprint TEXT NOT NULL CHECK (request_fingerprint ~ '^[0-9a-f]{64}$'),
    profile_sha256 TEXT NOT NULL CHECK (profile_sha256 ~ '^[0-9a-f]{64}$'),
    plan_sha256 TEXT NOT NULL CHECK (plan_sha256 ~ '^[0-9a-f]{64}$'),
    approval_request_sha256 TEXT NOT NULL CHECK (approval_request_sha256 ~ '^[0-9a-f]{64}$'),
    idempotency_key TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    created_by TEXT NOT NULL,
    schema_version TEXT NOT NULL DEFAULT '1.0.0',
    CONSTRAINT prediction_designs_project_fk
        FOREIGN KEY (project_id, organization_id)
        REFERENCES projects (id, organization_id),
    CONSTRAINT prediction_designs_snapshot_fk
        FOREIGN KEY (dataset_version_id, organization_id)
        REFERENCES snapshot_profiles (dataset_version_id, organization_id),
    CONSTRAINT prediction_designs_approval_fk
        FOREIGN KEY (approval_id, organization_id)
        REFERENCES approval_requests (id, organization_id),
    CONSTRAINT prediction_designs_id_organization_uq
        UNIQUE (plan_id, organization_id),
    CONSTRAINT prediction_designs_idempotency_uq
        UNIQUE (organization_id, project_id, idempotency_key)
);

CREATE INDEX prediction_designs_project_time_idx
    ON prediction_designs (organization_id, project_id, created_at DESC);

ALTER TABLE prediction_designs ENABLE ROW LEVEL SECURITY;
ALTER TABLE prediction_designs FORCE ROW LEVEL SECURITY;
CREATE POLICY prediction_designs_tenant_select ON prediction_designs
    FOR SELECT USING (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
CREATE POLICY prediction_designs_tenant_insert ON prediction_designs
    FOR INSERT WITH CHECK (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
