# CSV snapshot and profile slice

## What works

For an existing project, the control plane accepts CSV bytes and produces one
lineage-linked result containing:

1. an immutable staged-source definition and SHA-256;
2. a deterministic approved snapshot plan;
3. a real Zstandard-compressed Parquet artifact;
4. an immutable snapshot manifest with source watermark, schema, counts, checksums,
   adapter/engine versions, and producer lineage;
5. an aggregate-only tabular profile read back from the Parquet artifact; and
6. an authoritative repository record plus `snapshot.published` audit event.

The endpoint is:

```text
POST /v1/projects/{project_id}/csv-snapshots
Content-Type: text/csv
X-Nunmai-File-Name: customers.csv
Idempotency-Key: at-least-16-safe-characters
```

Query parameters support a one-character `delimiter`, one-character
`quote_character`, and `has_header`. The response can later be retrieved from:

```text
GET /v1/projects/{project_id}/snapshot-profiles
```

## Safety and reproducibility

- The tenant comes only from the validated request context; the body cannot select
  an organization or artifact path.
- IDs and artifact URIs derive opaquely from tenant, project, and idempotency scope.
- A staged source is checked against its declared byte size and SHA-256 before use.
- Artifact writes accept identical retries and reject different bytes at an existing
  URI. The manifest is published only after its Parquet part exists.
- Adapter results must conform to the exact compiled plan and canonical tenant path.
- Profiles expose aggregate statistics but no sample rows or most-common values.
- Snapshot/profile metadata is append-only under forced PostgreSQL RLS.
- PyArrow is pinned to `25.0.1`; exact engine version is recorded in the manifest.

## Current limits

- This first endpoint is synchronous and limited to 10 MB so request workers cannot
  accidentally become unbounded data workers.
- The zero-setup artifact store maps `nunmai://` paths to a local directory. The S3
  implementation for the local SeaweedFS dependency is the next storage task.
- Local execution records a deterministic adapter-runtime fingerprint in the
  required image-digest field. Release execution must supply the actual immutable
  worker image digest.
- Profiling is structural/statistical only. Semantic classification, objective
  selection, leakage decisions, preparation, baseline training, and MLflow tracking
  are implemented downstream; AutoGluon candidates, prediction, and monitoring remain
  downstream governed stages.
- The checksum-migrated local PostgreSQL path and cross-tenant RLS test now pass
  against Docker Compose. The snapshot endpoint itself still runs synchronously
  on the host; its broader worker execution path remains future work.
