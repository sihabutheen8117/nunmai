CREATE TABLE organizations (
    id TEXT PRIMARY KEY CHECK (id ~ '^org_[0-9a-f-]{36}$'),
    name TEXT NOT NULL CHECK (length(btrim(name)) > 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    schema_version TEXT NOT NULL DEFAULT '1.0.0'
);

CREATE TABLE projects (
    id TEXT PRIMARY KEY CHECK (id ~ '^prj_[0-9a-f-]{36}$'),
    organization_id TEXT NOT NULL REFERENCES organizations(id),
    name TEXT NOT NULL CHECK (length(btrim(name)) > 0),
    description TEXT NOT NULL DEFAULT '',
    prediction_goal TEXT,
    status TEXT NOT NULL CHECK (status IN ('draft', 'active', 'archived')),
    created_at TIMESTAMPTZ NOT NULL,
    created_by TEXT NOT NULL,
    schema_version TEXT NOT NULL DEFAULT '1.0.0'
);

CREATE UNIQUE INDEX projects_organization_name_uq
    ON projects (organization_id, lower(name));

CREATE INDEX projects_organization_created_idx
    ON projects (organization_id, created_at DESC);

CREATE TABLE audit_events (
    id TEXT PRIMARY KEY CHECK (id ~ '^aud_[0-9a-f-]{36}$'),
    organization_id TEXT NOT NULL REFERENCES organizations(id),
    actor_id TEXT NOT NULL,
    action TEXT NOT NULL,
    resource_type TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    occurred_at TIMESTAMPTZ NOT NULL,
    correlation_id TEXT NOT NULL,
    schema_version TEXT NOT NULL DEFAULT '1.0.0'
);

CREATE INDEX audit_events_organization_time_idx
    ON audit_events (organization_id, occurred_at DESC);

ALTER TABLE projects ENABLE ROW LEVEL SECURITY;
ALTER TABLE projects FORCE ROW LEVEL SECURITY;
CREATE POLICY projects_tenant_isolation ON projects
    USING (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    )
    WITH CHECK (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );

ALTER TABLE audit_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_events FORCE ROW LEVEL SECURITY;
CREATE POLICY audit_events_tenant_isolation ON audit_events
    USING (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    )
    WITH CHECK (
        organization_id = NULLIF(current_setting('app.current_organization_id', true), '')
    );

