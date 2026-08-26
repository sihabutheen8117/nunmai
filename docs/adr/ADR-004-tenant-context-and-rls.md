# ADR-004: Tenant context and PostgreSQL row-level security

- Status: Accepted
- Date: 2026-08-24
- Owners: Platform engineering

## Context

Nunmai must prevent cross-organization data access across synchronous APIs,
background jobs, and future service boundaries. Application query filters alone
are too easy to omit, and connection pools can accidentally retain session state.

## Decision

Production tenant and actor identity will be derived from a validated identity
token plus policy decision. The `X-Nunmai-Tenant-ID` header remains a Phase 0
local-development mechanism only and must be disabled before production.

Every PostgreSQL transaction that touches a tenant-owned table must set:

```sql
SELECT set_config('app.current_organization_id', $1, true);
```

The final `true` scopes the setting to the current transaction. Tenant-owned
tables enable and force row-level security, with both `USING` and `WITH CHECK`
policies based on that setting. Repository methods set tenant context before the
first tenant-table statement. A project and its audit event are written in one
transaction.

Workers will receive a signed, immutable execution envelope containing the
organization, actor/service principal, correlation ID, and authorized resource
IDs. They will apply the same transaction-local database context.

## Consequences

- Missing tenant context fails closed: RLS returns no rows and rejects writes.
- Reused pooled connections cannot inherit a previous transaction's tenant.
- Integration tests need a non-superuser database role because PostgreSQL
  superusers bypass RLS.
- Global administration requires explicit, separately authorized code paths; it
  must not disable RLS for ordinary requests.
- Identity-token integration and the production removal of tenant selection by
  headers remain release gates.
