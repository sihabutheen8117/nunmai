# Accepted Retrained-Model Package Slice

Status: implemented and live-verified against PostgreSQL and SeaweedFS

## Boundary

Only an authoritatively `accepted` retrained challenger and its exact terminal
acceptance transition can enter this packaging path. The service clones the
retained challenger bytes, derives a serving signature from the approved
preparation, builds a retraining-specific BentoML package, and requires source,
packaged, and HTTP-style inference probes to match within `1e-12`.

The immutable result always records `promotion_authorized: false`,
`champion_alias_changed: false`, and `production_traffic_authorized: false`.
Packaging validates a deployment artifact; it does not change a champion alias
or route traffic.

## Evidence and APIs

`RetrainedModelPackageManifest` binds the passing comparison, challenger model
artifact and exact byte clone, terminal acceptance transition, incumbent package,
approved preparation, serving signature, image/runtime identity, parity report,
and canonical artifact fingerprints.

- `POST /v1/projects/{project_id}/retraining-comparisons/{comparison_id}/candidate/package`
  creates or exactly replays the one immutable package for the accepted model.
- `GET /v1/projects/{project_id}/retrained-model-packages` lists tenant-scoped
  retained evidence.

The package audit event is deterministically chained after the retrained-model
acceptance transition. Reusing an idempotency key or model with different evidence
fails closed.

## Persistence and isolation

Migration `0019_retrained_model_packages.sql` adds the append-only
`retrained_model_packages` table. Exact foreign keys bind the project, candidate,
comparison, model version, approved preparation, acceptance transition, and
incumbent package. One package is allowed per candidate/model, tenant idempotency
is unique, forced RLS is enabled, and `nunmai_app` receives only `SELECT, INSERT`.

The PostgreSQL adapter locks the accepted model row and reloads the candidate,
acceptance transition, and incumbent package in the same transaction before it
inserts the manifest and audit event.

## Verification

Domain and API coverage proves accepted-only execution, exact challenger-byte
cloning, training/serving parity, immutable replay, tenant hiding, audit
predecessor binding, and literal false downstream authorities. PostgreSQL unit
coverage verifies the authoritative lock, atomic write, and read/list paths;
migration tests verify append-only grants, constraints, and forced-RLS policy.

The live PostgreSQL/SeaweedFS lifecycle test continues from comparison through
nomination, acceptance, packaging, replay, tenant isolation, and forced RLS on the
new table. Migration 0019 is applied and checksum-idempotent, and the lifecycle
passes through the non-superuser application role.

The latest repository checkpoint collects 218 tests: 214 pass and four opt-in
integrations skip in the default run; all four pass live. Fifty-seven JSON Schemas
plus OpenAPI and TypeScript regenerate byte-stably. Python compilation, topology,
security, benchmark, supply-chain, worker/release validators, both TypeScript
checks, and the optimized Next.js 16.3.2 build pass.

## Remaining boundaries

Production promotion, champion aliases, traffic, identity/OPA, staging evidence,
serving SLOs, and registry-grade release provenance remain separate future
boundaries.
