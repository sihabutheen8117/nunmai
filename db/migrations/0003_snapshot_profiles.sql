CREATE TABLE snapshot_profiles (
    dataset_version_id TEXT PRIMARY KEY CHECK (dataset_version_id ~ '^dsv_[0-9a-f-]{36}$'),
    organization_id TEXT NOT NULL REFERENCES organizations(id),
    project_id TEXT NOT NULL,
    source_id TEXT NOT NULL CHECK (source_id ~ '^src_[0-9a-f-]{36}$'),
    run_id TEXT NOT NULL CHECK (run_id ~ '^run_[0-9a-f-]{36}$'),
    profile_id TEXT NOT NULL CHECK (profile_id ~ '^pro_[0-9a-f-]{36}$'),
    source_definition JSONB NOT NULL,
    snapshot_manifest JSONB NOT NULL,
    profile JSONB NOT NULL,
    snapshot_manifest_sha256 TEXT NOT NULL CHECK (snapshot_manifest_sha256 ~ '^[0-9a-f]{64}$'),
    profile_sha256 TEXT NOT NULL CHECK (profile_sha256 ~ '^[0-9a-f]{64}$'),
    idempotency_key TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    created_by TEXT NOT NULL,
    schema_version TEXT NOT NULL DEFAULT '1.0.0',
    CONSTRAINT snapshot_profiles_project_fk
        FOREIGN KEY (project_id, organization_id)
        REFERENCES projects (id, organization_id),
    CONSTRAINT snapshot_profiles_id_organization_uq
        UNIQUE (dataset_version_id, organization_id),
    CONSTRAINT snapshot_profiles_profile_tenant_uq
        UNIQUE (profile_id, organization_id),
    CONSTRAINT snapshot_profiles_idempotency_uq
        UNIQUE (organization_id, project_id, idempotency_key)
);

CREATE INDEX snapshot_profiles_project_time_idx
    ON snapshot_profiles (organization_id, project_id, created_at DESC);

ALTER TABLE snapshot_profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE snapshot_profiles FORCE ROW LEVEL SECURITY;
CREATE POLICY snapshot_profiles_tenant_select ON snapshot_profiles
    FOR SELECT USING (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
CREATE POLICY snapshot_profiles_tenant_insert ON snapshot_profiles
    FOR INSERT WITH CHECK (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );
