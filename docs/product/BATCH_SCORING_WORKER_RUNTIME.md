# Durable Batch-Scoring Worker Runtime

Status: local Linux acceptance and release workflow implemented; release execution and approval remain open.

## Boundary

`apps/worker/dagster_batch` is the isolated Linux/AMD64 runtime for the
`nunmai_batch_prediction` Dagster code location. It reloads one already-authorized
submission from PostgreSQL, reads the exact immutable package and CSV from S3,
executes the embedded AutoGluon deployment clone through
`BentoMLPackageBatchRuntime`, writes canonical Parquet, and appends terminal
evidence. Dagster run config contains opaque IDs only.

The image pins Python 3.13.15, AutoGluon Tabular 1.6.1, BentoML 1.4.39,
Dagster 1.13.15, and Psycopg 3.3.4. Its binary-only lock contains 130 exact
packages and 2,644 SHA-256 distribution hashes. The process runs as numeric
UID/GID 10001 with bounded numerical thread pools. The slim image obtains its
OpenMP runtime from the hash-locked scikit-learn wheel rather than an unpinned OS
package transaction.

## Acceptance fixtures

`acceptance_fixture.py` runs with no network. It trains a bounded real GBM,
executes the immutable package in the batch adapter, starts the exact generated
BentoML service, calls `/v1/predict`, and requires batch and HTTP probabilities to
match the source model within `1e-12`.

`durable_acceptance_fixture.py` uses the local Compose network. It creates a
synthetic non-production governed lifecycle, publishes artifacts to SeaweedFS,
persists authority in PostgreSQL, submits through Dagster GraphQL, reconciles and
uses the bounded retry contract when needed, then verifies the canonical Parquet
from S3. It is resumable by immutable idempotency keys and never authorizes
production traffic.

The accepted local image is
`sha256:ae3067fcaa5f9aed61dea1f90823242aaf8b60d3bfbfc13ae02216a9cd6dbbfb`.
The network-isolated fixture passed with 32 batch rows, three HTTP rows, and zero
probability delta. The fresh durable run completed in one Dagster attempt with 24
rows and transitions `submitted -> queued -> running -> succeeded`. The durable
fixture accepts a bounded namespace; namespace `v6` supplied the current proof so
a new immutable lifecycle could be exercised
without editing its source. Exact hashes and run identifiers are retained in
`runtime-manifest.json`.

## Local commands

```powershell
python scripts/validate_batch_scoring_worker.py
docker build --file apps/worker/dagster_batch/Dockerfile --tag nunmai-batch-worker:local .
docker run --rm --network none --cpus 2 --memory 4g nunmai-batch-worker:local `
  python /opt/nunmai/apps/worker/dagster_batch/acceptance_fixture.py
docker compose -f infra/compose/docker-compose.yml up -d --wait
```

The durable fixture additionally requires `NUNMAI_ACCEPTANCE_IMAGE_DIGEST` to be
the inspected local image ID and the healthy Compose profile.

## Release gate

Local Docker evidence is not release provenance. The runtime remains
release-ineligible until Linux CI acceptance, SBOM and license-owner approval,
the HIGH/CRITICAL vulnerability policy, an immutable registry digest, and
signature/provenance attestation all pass. The package contract also remains
explicitly separate from production promotion and online traffic authorization.

`.github/workflows/batch-scoring-worker-release.yml` now provides the bounded
release path. A manual dispatch or `batch-scoring-worker-v*` tag validates the
immutable inputs, builds and publishes Linux/AMD64 to GHCR, records the returned
registry digest, and runs that digest with networking disabled. It attaches
BuildKit SBOM/provenance, retains CycloneDX license and JSON vulnerability
evidence, enforces the HIGH/CRITICAL policy, signs and verifies the digest with
GitHub OIDC/Cosign, adds a registry attestation, and retains the evidence for 90
days.

All release actions are full-SHA pinned and the shared dispatch/owner-review
procedure is in `RELEASE_EXECUTION_RUNBOOK.md`.

The workflow does not set `release_gate.eligible`. A release owner must review
the generated image-specific license/SBOM and security findings, confirm the
signature and attestation against the immutable digest, and record the named
approval before eligibility can change.
