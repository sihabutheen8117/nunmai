# Nunmai Predictive Intelligence Platform

Nunmai turns structured data into governed, reproducible, deployable, and monitored prediction systems. This repository is implementing the tabular golden path through Phase 2 and the packaging, durable scoring, delayed-label monitoring, typed alert, retraining review, bounded challenger-comparison, retrained-candidate acceptance, accepted-retrained-model packaging, and immutable-artifact retention boundaries for Phase 3.

## Current development slice

- Versioned `PipelinePlan` contract with an approved operator allowlist.
- FastAPI control-plane skeleton with tenant-aware project and audit endpoints.
- PostgreSQL adapter with transaction-scoped tenant context and forced RLS.
- CSV/Parquet and PostgreSQL source/snapshot contracts with immutable manifests.
- Runnable local CSV-to-Parquet snapshot and aggregate-profile API slice.
- Approval-gated binary-classification design planner with leakage-safe features.
- Approved-only preparation, retained logistic baseline, governed AutoGluon candidate training, immutable candidate acceptance/rejection, accepted-only BentoML package validation, durable traceable batch scoring, delayed labels, and aggregate drift/performance evidence.
- Exact URI-and-fingerprint orphan registration with append-only evidence and guarded local/S3 cleanup after a 24-hour minimum grace period.
- Replaceable source-adapter protocol and normalized error/conformance boundary.
- Append-only approvals, typed audit events, and governed champion promotion.
- Executable data classification and deterministic handling decisions.
- Pinned synthetic churn benchmark for leakage, reproducibility, drift, and scoring checks.
- Deterministic dependency inventory, license gate, and SPDX 2.3 source-lock SBOM.
- Next.js product shell plus guided candidate-review, batch-scoring, monitoring, and retraining-review workspaces.
- Generated OpenAPI-to-TypeScript contract package.
- Initial architecture decision records and local dependency stack.
- Contract, domain, and API tests.

## Repository map

```text
apps/api/                         FastAPI control plane
apps/web/                         Next.js product shell
apps/worker/autogluon/            Isolated, locked AutoGluon candidate runtime
apps/worker/dagster_batch/         Locked durable scoring image and Dagster location
packages/python/nunmai_contracts/ Shared Pydantic contracts
packages/python/nunmai_adapters/  External-engine adapter boundaries
packages/typescript/api-client/   Generated TypeScript API types
contracts/                        Generated schemas and examples
docs/adr/                         Architecture decision records
infra/compose/                    Local infrastructure
tests/                            Contract and API tests
```

## Python setup

The control plane supports Python 3.12 or newer. The optional AutoGluon candidate
worker must use Python 3.12 or 3.13 because the pinned engine does not support
Python 3.14.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
.\.venv\Scripts\python.exe -m pip install -e . --no-deps
.\.venv\Scripts\python.exe scripts\export_contracts.py
.\.venv\Scripts\python.exe scripts\export_openapi.py
.\.venv\Scripts\python.exe scripts\validate_topologies.py
.\.venv\Scripts\python.exe scripts\validate_security_contracts.py
.\.venv\Scripts\python.exe scripts\run_acceptance_benchmark.py
.\.venv\Scripts\python.exe scripts\validate_autogluon_worker.py
.\.venv\Scripts\python.exe scripts\validate_batch_scoring_worker.py
.\.venv\Scripts\python.exe scripts\validate_evidently_worker.py
.\.venv\Scripts\python.exe scripts\generate_supply_chain.py --check
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m uvicorn nunmai_api.main:app --reload
```

The API is available at `http://127.0.0.1:8000`; interactive OpenAPI documentation is at `/docs`.

During Phase 0 only, local requests supply `X-Nunmai-Tenant-ID`. Production tenant context will come from a validated identity token and cannot be selected from a request body.

## Web setup

```powershell
& 'C:\Program Files\nodejs\npm.cmd' install
& 'C:\Program Files\nodejs\npm.cmd' run contracts:types
& 'C:\Program Files\nodejs\npm.cmd' run dev:web
```

The web application is available at `http://127.0.0.1:3000`.
The governed reviewer workspace is available at `http://127.0.0.1:3000/model-review`.
The batch setup, progress, download, and lineage workspace is available at
`http://127.0.0.1:3000/batch-scoring`.
The delayed-label, drift, and performance workspace is available at
`http://127.0.0.1:3000/monitoring`.
The dedicated proposal and candidate-comparison review workspace is available at
`http://127.0.0.1:3000/retraining-review`.
Its server-side evidence proxy uses `NUNMAI_API_URL` and defaults to the local
control plane at `http://127.0.0.1:8000`.

## Local platform dependencies

When Docker is available:

```powershell
docker compose -f infra\compose\docker-compose.yml up -d
```

The local Compose profile binds PostgreSQL, S3-compatible object storage, the
Dagster UI, and MLflow only to loopback. An internal data network carries service
traffic while a separate bridge makes only those declared host ports reachable.
It bootstraps separate non-superuser database owners and idempotently creates the
`nunmai-artifacts` bucket. See `infra/compose/README.md` for endpoints, boundaries,
runtime verification, and limitations.

On a fresh volume, run the checksum migration command below before starting the
API. Existing volumes created by an older profile require an explicit
migration/baseline review; do not silently recreate or delete them.

Set `NUNMAI_DATABASE_URL` to select PostgreSQL persistence. When it is unset, the
API uses the in-memory adapter so contract work and tests remain zero-setup. Apply
the checksum-verified migrations before starting the API against PostgreSQL:

```powershell
$env:NUNMAI_DATABASE_URL = 'postgresql://...'
.\.venv\Scripts\python.exe scripts\migrate.py
```

Migration files are forward-only and execute in one database transaction. The
runner rejects changed checksums and missing applied files. Database URLs are read
only from the environment so credentials do not appear in process arguments.

Set `NUNMAI_S3_ENDPOINT_URL`, `NUNMAI_S3_BUCKET`, and the scoped
`NUNMAI_S3_ACCESS_KEY_ID`/`NUNMAI_S3_SECRET_ACCESS_KEY` variables to select the
signed S3-compatible artifact adapter. Otherwise artifacts remain under
`NUNMAI_ARTIFACT_ROOT`. Set `NUNMAI_DAGSTER_GRAPHQL_URL` only when the separate
`nunmai_batch_worker` code location is reachable; the zero-setup default uses the
same orchestration contract with an inline development executor.

Organization creation is deliberately unavailable through the development tenant
header. An operator can bootstrap a known opaque organization ID through the
audited, idempotent command:

```powershell
.\.venv\Scripts\python.exe scripts\bootstrap_organization.py `
  --organization-id org_00000000-0000-4000-8000-000000000001 `
  --name 'Development organization' `
  --actor-id usr_00000000-0000-4000-8000-000000000001
```

The optional live RLS test requires a migrated, non-superuser test database:

```powershell
$env:NUNMAI_TEST_DATABASE_URL = 'postgresql://...'
$env:NUNMAI_TEST_ADMIN_DATABASE_URL = 'postgresql://...'
.\.venv\Scripts\python.exe -m pytest -m integration
```

The opt-in live S3 test uses the separate `NUNMAI_TEST_S3_ENDPOINT_URL`,
`NUNMAI_TEST_S3_BUCKET`, `NUNMAI_TEST_S3_ACCESS_KEY_ID`, and
`NUNMAI_TEST_S3_SECRET_ACCESS_KEY` variables. It writes one fixed immutable smoke
object so repeated runs do not accumulate artifacts.

## Source and snapshot boundary

The first Phase 1 path now accepts a raw `text/csv` request for an existing
tenant-scoped project. It stages the exact bytes under an opaque source path,
checks their size and SHA-256, compiles the existing engine-neutral snapshot plan,
uses pinned PyArrow to publish real Parquet, writes the manifest last, then profiles
the published Parquet. Exact idempotent retries reuse the same IDs and evidence;
reusing the key with different bytes fails.

Profiles contain schema, counts, missingness, cardinality, numeric ranges/means,
string-length statistics, and deterministic quality hints. They deliberately do
not store sample or top row values. The combined snapshot/profile result is stored
through the repository boundary and emits a typed `snapshot.published` audit event.

The current endpoint is intentionally limited to 10 MB and synchronous execution.
The artifact boundary now supports both the zero-setup local store and signed,
conditional-create S3 publication; moving snapshot execution itself behind
Dagster remains future work. PostgreSQL ingestion remains on the same snapshot
contract. See `docs/product/CSV_SNAPSHOT_PROFILE_SLICE.md`.

All adapters publish Parquet parts below the plan's opaque tenant path and return a
manifest containing checksums, counts, schema, source watermarks, adapter/engine
versions, run lineage, and the producing image digest. The manifest is accepted
only if it fulfills the exact approved plan. dlt-backed extraction, credential
resolution, PostgreSQL execution, and remote S3 publication remain Phase 1 work.

## Prediction-design boundary

`POST /v1/projects/{project_id}/prediction-designs` turns an exact snapshot/profile
into a deterministic binary-classification plan. The caller supplies business
semantics—target, positive class, entity/time keys, and field availability—while
the engine performs structural validation, leakage-safe feature exclusion, typed
preparation planning, split selection, quality gates, and baseline/monitoring
defaults. Missing or unknown availability fails closed with machine-readable
blockers.

Every successful proposal includes column-level decisions and a frozen pending
approval request requiring an independent ML reviewer. Proposal, approval, and
chained audit evidence are stored atomically under tenant RLS. Reviewers use the
tenant-scoped proposal review and append-only decision endpoints; self-approval,
unqualified roles, replacement decisions, and cross-tenant reads fail closed.
Approval status is derived from immutable evidence, and the execution guard returns
only a matching, approved, unexpired plan. Both preparation and baseline training
freshly consume that guard.
See `docs/product/PREDICTION_DESIGN_SLICE.md`.

## Prepared-dataset boundary

`POST /v1/projects/{project_id}/prediction-designs/{plan_id}/preparations`
executes only a freshly loaded, independently approved, unexpired design. It
verifies the exact Parquet snapshot, target and entity quality, and positive
class; creates deterministic train/validation/test partitions; fits preparation
parameters on training rows only; and publishes numeric prepared Parquet plus a
checksummed transformer and manifest. A project-scoped GET lists prior immutable
manifests.

The path is synchronous and local for now. Unsupported operators or quality
rules fail closed, time splits retain entity groups and enforce their embargo,
and every partition must contain both target classes. See
`docs/product/PREPARATION_SLICE.md`.

## Retained-baseline boundary

`POST /v1/projects/{project_id}/preparations/{preparation_run_id}/baseline`
trains one deterministic L2-regularized logistic model from the immutable train
partition. It selects the business-cost threshold on validation only, evaluates
the untouched test partition once, and retains coefficients, preprocessing
parameters, signature, partition metrics, confusion/cost evidence, code identity,
and exact preparation/approval lineage. The model is atomically registered with
an append-only `model.registered` audit event; a project-scoped GET lists retained
experiments.

Experiment tracking remains zero-setup when no remote URI is configured. When
`NUNMAI_MLFLOW_TRACKING_URI` is set, the MLflow REST adapter logs safe parameters,
aggregate metrics, and immutable lineage hashes, then binds the returned MLflow
experiment/run IDs into the Nunmai manifest. See `docs/product/BASELINE_SLICE.md` and
`docs/product/MLFLOW_TRACKING_SLICE.md`.

## Governed candidate boundary

`POST /v1/projects/{project_id}/preparations/{preparation_run_id}/candidate`
requires the approved prepared dataset and its frozen retained baseline. The
AutoGluon adapter receives train and validation arrays only during model selection;
the selected model is then evaluated once on test. The run enforces an engine,
time, CPU, GPU, memory-soft-limit, and model-count budget and retains the model
bundle, leaderboard, feature importance, full aggregate metrics, baseline deltas,
resource evidence, signature, and model card.

A candidate is nominated only when validation materiality, test confirmation,
latency, budget, and explanation gates pass. Nomination changes the registered
model to `candidate` and creates an independent ML-reviewer acceptance request.
No-go runs remain registered evidence. The heavyweight runtime is intentionally
absent from the control-plane lock. Its separate worker now has a fully resolved,
hash-locked Linux/Python 3.13 dependency graph, digest-pinned non-root image,
fail-closed static validator, real-engine acceptance fixture, and Linux CI gate.
The fixture has passed locally with AutoGluon 1.6.1 on Python 3.12; the Linux image
remains release-ineligible until CI and supply-chain release evidence close the
manifest blockers. Python 3.14 returns a controlled
`autogluon_unsupported_python` failure. See
`docs/product/AUTOGLUON_CANDIDATE_SLICE.md` and
`docs/product/AUTOGLUON_WORKER_RUNTIME.md`.

The candidate acceptance GET/decision endpoints derive status from the frozen
request and append-only human decisions. A qualified approval or rejection
atomically records the decision, updates `candidate` to `accepted` or `rejected`,
retains a typed transition linked to exact candidate evidence, and writes chained
audit events. Exact retries are idempotent, and no-go, expired, unqualified,
post-terminal, and cross-tenant attempts fail closed. Acceptance authorizes the
next packaging checks; it does not deploy or promote the model. See
`docs/product/CANDIDATE_ACCEPTANCE_SLICE.md`. The `/model-review` workspace now
exposes the retained comparison, model-card, budget, explanation, lineage, and
acceptance evidence and records qualified live decisions through a same-origin,
server-side API boundary. See `docs/product/MODEL_REVIEW_UI_SLICE.md`.

`POST /v1/projects/{project_id}/candidate-experiments/{experiment_id}/package`
now accepts only an authoritative `accepted` model and its exact transition. It
bundles the frozen training transformer, candidate deployment clone, and strict
signature; compiles raw synthetic probes through source and packaged preprocessing;
compares features, probabilities, and classes; then retains a digest-pinned Bento
and OCI image record with `production_traffic_authorized: false`. Exact retries
reuse the immutable package, while pending, rejected, tampered, drifted, and
cross-tenant evidence fails closed. The compatible Linux scoring image now runs
the real embedded AutoGluon package through both the batch adapter and the exact
generated BentoML 1.4.39 `/v1/predict` service with zero probability delta. Full
`BentoMLCliPackager` containerization and registry provenance remain release work. See
`docs/product/BENTOML_PACKAGE_SLICE.md`.

`POST /v1/projects/{project_id}/model-packages/{deployment_id}/batch-predictions`
is the completed-manifest compatibility path. The durable path is
`POST /v1/projects/{project_id}/model-packages/{deployment_id}/batch-jobs`; it
stages the immutable input before contacting an executor, records append-only
submitted/queued/running/failed/cancelled/succeeded attempt transitions, and
supports bounded exact-input retry, cancellation requests, and Dagster status
reconciliation. Both paths score only from the exact `package_validated` record,
publish deterministic prediction IDs and fully linked Parquet output, and store
aggregate-only telemetry. A signed S3-compatible adapter uses conditional-create
semantics. Ordinary artifact consumers expose no list or overwrite operation; the
separate retention boundary adds only exact fingerprint-and-ETag-guarded deletion.
The Dagster job definition consumes only opaque IDs and reloads authoritative
evidence inside the worker. The `/batch-scoring` workspace now shows durable attempts and provides
rationale-gated retry, cancellation, and reconciliation controls. The compatible
130-package/2,644-hash Linux image is loaded in local Compose and a fresh 24-row
run has passed PostgreSQL/S3/Dagster in one attempt. See
`docs/product/BATCH_PREDICTION_SLICE.md` and
`docs/product/BATCH_SCORING_WORKER_RUNTIME.md`.

Successful prediction batches now accept an append-only sequence of disjoint
delayed-label CSV increments keyed by deterministic prediction ID. The monitoring
path validates every ID against the exact retained Parquet output, rejects both
retained and concurrent overlap, stores row-level labels only in tenant artifacts,
and produces cumulative aggregate PSI input drift, positive-prediction-rate drift,
and delayed-label classification performance. PostgreSQL stores only tenant/job-
bound one-way membership commitments for atomic uniqueness; they are never
returned by the API. The native Evidently snapshot, report manifest, cumulative
label lineage, and typed audits are append-only; `/monitoring` exposes only
aggregate evidence. Evidently 0.7.21 now
has a separate 75-package, 1,630-hash Linux worker lock, pinned non-root image,
bounded real-preset fixture, static fail-closed validator, and live CI job without
entering the control-plane lock. The image and both presets also pass locally in
a network-disabled Linux/AMD64 container; registry release provenance remains
pending. See
`docs/product/DELAYED_LABEL_MONITORING_SLICE.md` and
`docs/product/EVIDENTLY_WORKER_RUNTIME.md`.

Typed threshold breaches create immutable proposal-only retraining evidence.
The dedicated review API and `/retraining-review` workspace derive decisions
from append-only approval evidence and freeze the incumbent, monitoring window,
metrics, materiality, coverage, and latency requirements. Approval requests only
the comparison. A distinct operations approver may then authorize one bounded
training and shared-window comparison run; the approved preparation is the only
training source and the monitoring window is evaluation-only. A passing
challenger can then be explicitly nominated by that operations actor as a new
`candidate` model version. A different ML reviewer accepts or rejects it through
an immutable terminal transition. An accepted retrained challenger can then be
cloned byte-for-byte into its own parity-validated immutable package. This later
package still does not change the champion, promote, or route traffic. See
`docs/product/MONITORING_ALERT_RETRAINING_SLICE.md` and
`docs/product/RETRAINING_PROPOSAL_REVIEW_SLICE.md`, and
`docs/product/RETRAINING_EXECUTION_COMPARISON_SLICE.md`, and
`docs/product/RETRAINED_CHALLENGER_ACCEPTANCE_SLICE.md`, and
`docs/product/RETRAINED_MODEL_PACKAGE_SLICE.md`.

## Immutable artifact-retention boundary

Artifacts left by a losing delayed-label publication are registered by exact
tenant URI, SHA-256, byte size, and source evidence. Candidates cannot become
eligible for at least 24 hours. A bounded operator sweep checks authoritative
references before deletion and records one immutable result: deleted, already
missing, retained by reference, or blocked because the fingerprint changed.
Local deletion re-hashes under a process lock; S3 deletion requires the expected
SHA-256 and an ETag `If-Match` guard. The path never discovers candidates by
listing a bucket or guessing from object names.

Migrations 0020 and 0021 retain candidate/resolution/audit evidence under forced
RLS with only `SELECT, INSERT` application grants. The delayed-label race is the
first automatically wired producer; partial-publication and abandoned-staging
contracts require source-specific reference checks before a producer is enabled.
See `docs/product/ARTIFACT_RETENTION_SLICE.md`.

## Governance boundary

Approval requests freeze the reviewed subject, evidence, expiry, and role/count
policy. Human decisions are append-only and cite the exact request fingerprint.
Candidate acceptance and production promotion are deterministic state/policy
checks. The `champion` is a revisioned alias to an accepted immutable model, not a
mutable model artifact. Audit events use a controlled action taxonomy and a
verified semantic-payload checksum; denied and failed attempts are first-class
outcomes.

## Environment topology

`infra/environments` contains validated local, staging, and production manifests.
Local-only identity headers and environment secrets fail validation in cluster
environments. Staging/production require Kubernetes, OIDC, OPA, OpenBao references,
TLS, forced RLS, default-deny networking, workload identities, explicit egress,
and digest-pinned workload images. Production remains intentionally blocked until
the open hosting, residency, ownership, supply-chain, backup, and restore decisions
are resolved.

## Automated data-safety boundary

Every supported data use is evaluated against a versioned classification manifest,
its purpose, intended field use, payload form, destination, enforced controls, and
any required data-use authorization. The deterministic result is allow, add
machine-actionable controls, request human approval, or deny. Unclassified fields,
credential/model misuse, row values in telemetry/model tracking, and confidential
third-party LLM data fail closed. See `docs/security/THREAT_MODEL.md` and
`docs/security/DATA_CLASSIFICATION_POLICY.md`.

## Golden-path acceptance benchmark

`benchmarks/churn_v1/benchmark.json` defines a deterministic synthetic churn
classification scenario with pinned train/holdout/drift fingerprints, explicit
prediction-time semantics, safe features, post-outcome leakage traps, acceptance
thresholds, and a lightweight reference scorer. CI fails on unexpected data
changes, non-reproducible replay, temporal overlap, missed leakage/drift, weak
reference signal, or an exceeded test scoring budget. This is a Phase 0 engineering
gate; it is not customer data or the final AutoML/baseline implementation.

## Supply-chain evidence

`security/generated` contains a deterministic dependency inventory, license report,
and SPDX 2.3 JSON SBOM generated from the Python/npm locks. CI rejects unpinned
direct dependencies, lock drift, unknown/blocked license declarations, untracked
review requirements, stale exceptions, and stale generated evidence. The current
license report deliberately blocks release pending review of Psycopg, optional
Sharp/libvips artifacts, and `caniuse-lite`; it is not legal approval. See
`security/README.md`.

## Plans and project memory

- Master plan: `Project Details and Plans/Nunmai_Master_Implementation_Plan.md`
- Current implementation state: `Memory/CURRENT_STATE.md`
- Durable project memory: `Memory/PROJECT_MEMORY.md`
