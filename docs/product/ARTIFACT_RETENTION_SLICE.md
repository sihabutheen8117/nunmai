# Immutable Artifact Retention and Orphan-Sweep Slice

Status: implemented and live-verified against PostgreSQL and SeaweedFS

## Boundary

Cleanup begins only from an explicitly registered immutable object with an exact
tenant-scoped URI, SHA-256 digest, byte size, source resource, and discovery time.
The service does not list a bucket, infer ownership from a key pattern, or delete
an object merely because no database row was found.

Candidates retain a minimum 24-hour grace period. The v1 contract supports
delayed-label publication races, partial publications, and abandoned staging
from label-batch, run, or dataset-version producers. The delayed-label API is the
first wired producer: when a losing concurrent publication has already written
its label and manifest objects, it verifies their exact bytes and registers both
objects instead of leaving untracked storage behind.

Registration accepts 1 to 100 already-written artifacts and creates deterministic
candidate and audit identifiers. It is an internal service boundary, not a
general-purpose deletion API.

## Safe resolution

One bounded tenant/project sweep loads only candidates whose `delete_after` time
has passed. Each candidate receives exactly one append-only outcome:

- `deleted` when the referenced URI still contains the registered bytes and the
  guarded deletion succeeds;
- `already_missing` when the exact URI no longer exists;
- `retained_reference` when authoritative repository evidence references the URI;
- `blocked_fingerprint_mismatch` when the URI now contains different bytes or an
  S3 conditional delete detects a concurrent change.

The local development store hashes the file under its process lock before
unlinking it. The S3 adapter performs a signed read, validates SHA-256, requires
an ETag, and sends that ETag as `If-Match` on the signed delete. A missing ETag,
unexpected storage response, or transport failure stops the sweep rather than
falling back to an unguarded delete.

The current authoritative reference check covers retained delayed-label data and
manifest URIs. Any producer that begins registering partial-publication or
abandoned-staging candidates must first extend that repository check to every
table that can retain its object. Contract support alone is not permission to
enable a new producer.

## Evidence and persistence

`ArtifactOrphanCandidate`, `ArtifactOrphanResolution`, and
`ArtifactSweepReport` are strict versioned contracts. Registration and resolution
emit chained `artifact.orphan_registered` and `artifact.orphan_resolved` audit
events using policy version `artifact-retention-v1` and exact evidence hashes.

Migration `0020_artifact_orphan_retention.sql` adds the candidate and resolution
ledgers, the two audit actions, tenant/project constraints, the 24-hour database
check, one resolution per candidate, forced RLS, and only `SELECT, INSERT` grants
for `nunmai_app`. Migration `0021_generalize_artifact_orphan_sources.sql` expands
the source/reason checks without changing the append-only authority. Both
migrations are checksum-current and replay idempotently in the local database.

The operator entry point requires durable PostgreSQL configuration and a scoped
artifact store:

```powershell
.\.venv\Scripts\python.exe scripts\sweep_artifact_orphans.py `
  --organization-id org_... `
  --project-id prj_... `
  --correlation-id corr-retention-... `
  --limit 100
```

It prints one aggregate JSON report; it does not return object contents.

## Verification

Domain and adapter coverage proves the grace period, deterministic retry,
reference retention, local fingerprint mismatch, S3 SHA/ETag guards, missing
objects, and exact deletion outcomes. Repository and migration coverage proves
atomic candidate/audit registration, resolution conflicts, tenant scoping,
append-only grants, constraints, and forced RLS.

The live PostgreSQL/SeaweedFS test creates a tenant/project and exact object,
persists an expired candidate through the non-superuser application role, hides
it cross-tenant, deletes it through the ETag-guarded S3 path, and confirms the
terminal resolution row. All four opt-in PostgreSQL/S3 integrations pass.

The completed repository checkpoint collects 218 Python tests: 214 pass and four
live integrations skip in the default run. Fifty-seven JSON Schemas plus OpenAPI
and TypeScript regenerate byte-stably. Python compilation, topology, data-safety,
benchmark, 123-dependency supply-chain, all three worker integrity gates, the
BentoML packager release validator, both TypeScript checks, and the optimized
Next.js 16.3.2 build pass.

## Limits and next work

This slice is orphan cleanup, not the customer-specific legal retention policy,
storage lifecycle configuration, backup expiry, cryptographic erasure, or a
production scheduler. Only the delayed-label race is automatically registered
today. Production use still needs producer-specific reference coverage, workload
identity/OPA, operational scheduling and alerting, residency/retention decisions,
and staging evidence.
