# Traceable Batch Prediction Slice

Status: durable control-plane and live Linux PostgreSQL/S3/Dagster scoring runtime
verified; release provenance pending

## Purpose

This slice turns an exact immutable `package_validated` record into a tenant-scoped
batch prediction artifact. It does not create a champion alias, online deployment
revision, or production-traffic authorization. Every output row carries a
deterministic prediction ID plus deployment, model, package, approval, and plan
lineage for later label joins and audit resolution.

## Durable API and lifecycle

- `POST /v1/projects/{project_id}/model-packages/{deployment_id}/batch-jobs`
  stages a validated immutable input and creates the first durable attempt.
- `GET /v1/projects/{project_id}/batch-jobs` and
  `GET /v1/projects/{project_id}/batch-jobs/{batch_job_id}` expose the derived job
  view and complete attempt history.
- `POST .../batch-jobs/{batch_job_id}/retry` creates a bounded new attempt only
  after `failed` or `cancelled`.
- `POST .../batch-jobs/{batch_job_id}/cancel` records a cancellation request;
  `POST .../reconcile` normalizes terminal Dagster state.
- `POST /v1/projects/{project_id}/model-packages/{deployment_id}/batch-predictions`
  remains the synchronous completed-manifest compatibility path.
- The existing completed list, get, and download endpoints continue to expose
  verified immutable Parquet outputs.

The durable view is derived from one immutable submission and append-only attempt
transitions. An attempt follows `submitted -> queued -> running ->
succeeded|failed`, with `cancellation_requested -> cancelled` as the cancellation
branch. Failed or cancelled jobs may retry the same input and package up to three
attempts. Reusing an idempotency key with changed bytes, column roles, or package
evidence fails closed. The final successful manifest remains immutable and records
the winning attempt count.

## Input and output contract

The CSV is capped at 10 MB and 50,000 rows. Its header must contain exactly the
package raw serving-input columns, one distinct non-empty entity-key column, and
the optional event-time column. No missing or extra columns are accepted. Event
timestamps must include a timezone. The embedded frozen transformer remains
authoritative for null handling and typed feature conversion.

The output is Zstandard-compressed Parquet with this canonical schema:

- `prediction_id`, `entity_key`, `event_time`, and `scored_at`;
- `positive_probability` and `predicted_positive` using the retained threshold;
- `deployment_id`, `model_version_id`, `package_manifest_sha256`, `approval_id`,
  and `plan_id`.

Prediction IDs are deterministic UUIDv5 identifiers scoped to the immutable job
and row ordinal. Entity keys and prediction values remain in tenant-scoped
artifacts and are not copied into job, audit, orchestration, or web payloads.

## Package and lineage gates

Before staging or scoring, the service verifies the retained package manifest,
Bento bundle, parity artifact, accepted transition, package state, and artifact
checksums. `BentoMLPackageBatchRuntime` checks the embedded model, signature,
transformer, service, and preprocessor fingerprints, applies the frozen
transformer, and scores the packaged AutoGluon deployment clone.

The completed manifest binds the package, candidate, acceptance transition,
prepared data, transformer, source model/signature, OCI image digest, approval
request/decision, requester, executor, correlation ID, input/output hashes, and
runtime version. Telemetry retains only counts, sizes, timings, probability
aggregates, and a feature-matrix hash.

Migration `0010_batch_predictions.sql` retains completed evidence under forced
RLS. Migration `0011_durable_batch_execution.sql` adds immutable submissions and
append-only attempt transitions. Submission publication rechecks the exact
immutable package and atomically records the initial transition and audit. Each
later transition validates the complete state machine and relies on append-only
identity/sequence constraints for concurrency safety. Immutable parent reads
deliberately avoid row locks because their forced-RLS tables have no update
policy. Successful worker completion inserts the final manifest in the same
transaction. Denied retry/cancel requests and orchestration
failures are first-class audit outcomes with controlled reason codes.
Accepted retry and cancellation transitions retain only the operator rationale's
SHA-256 fingerprint; free-form rationale text is not copied into audit telemetry.

## Orchestration and object storage

`BatchOrchestrator` covers submit, status, and cancellation. The zero-setup adapter
returns an inline handle but executes through the same durable coordinator. The
Dagster GraphQL adapter targets `nunmai_batch_prediction`, sends only opaque IDs in
run config and tags, and reduces native errors to safe codes. The code-location
definition reloads the immutable submission, package, and input inside the worker
before recording `running` and a terminal transition.

`S3ArtifactStore` maps canonical `nunmai://tenants/...` URIs to one configured
path-style bucket, signs requests with AWS Signature Version 4, uses
`If-None-Match: *` for conditional creation, and accepts only byte-identical
retries. It exposes no list, overwrite, or delete operation. The local filesystem
adapter remains the no-configuration fallback.

The local Compose runtime now proves the real SeaweedFS path: signed conditional
creation, existence/read, identical replay, and a different-content conflict all
behave as required. That live check found and fixed a SigV4 defect where
`X-Amz-Meta-Sha256` was sent without being included in `SignedHeaders`. A focused
unit assertion plus an opt-in live integration test retain the regression guard.
Dagster web/daemon and GraphQL are healthy locally. Compose now loads the healthy
`nunmai_batch_worker` gRPC location on the internal network. The worker also
carries the Dagster PostgreSQL environment needed by launched run processes.

## Guided workspace

`/batch-scoring` uses the durable API. It lists validated packages, uploads an
exact-signature CSV, shows every attempt and safe failure code, accepts substantive
retry/cancellation rationales, reconciles external Dagster state, displays
aggregate evidence, downloads verified successful Parquet, and resolves
package/model/plan/preparation/approval lineage. Artifact URIs and row values stay
behind the same-origin server boundary.

## Current limits and next step

Docker and the shared control dependencies are available and verified. The
separate scoring runtime now has a 130-package/2,644-hash Linux lock, non-root
image, network-isolated real AutoGluon/BentoML batch-plus-HTTP parity proof, and a
fresh 24-row durable run through PostgreSQL, SeaweedFS, and Dagster. The local
image and run hashes are retained in its runtime manifest; they are development
evidence, not a signed release.

Attempts are whole-file and do not checkpoint partitions or resume a partial
output. Production identity, OPA authorization, storage retention, an automated
reconciler, and generic audit interception beyond this batch slice are also still
required.

Prediction IDs are now consumed by the delayed-label and monitoring slice in
`DELAYED_LABEL_MONITORING_SLICE.md`. The next batch-specific step is the
hash-locked image's CI/release evidence while partition checkpoint/resume and an
automated reconciliation service are designed. See
`BATCH_SCORING_WORKER_RUNTIME.md` for the runtime boundary and local proof.
