# Nunmai Predictive Intelligence Platform

## Master Implementation Plan

Status: Proposed execution baseline  
Plan date: 2026-08-24  
Target delivery: 20 weeks  
Assumed team: 6-8 people  
Architecture source: `Nunmai_Predictive_Platform_Final_Architecture (1).docx`

## 1. Purpose

This plan converts the approved architecture blueprint into a build sequence for a governed predictive-intelligence product. It is intentionally organized around one working vertical slice, measurable phase gates, and stable internal contracts.

The first release must prove that Nunmai can take a CSV or PostgreSQL dataset from connection through governed deployment and monitoring while retaining complete data, plan, model, approval, and prediction lineage.

## 2. Delivery strategy

### 2.1 Primary delivery rule

Build one complete golden path before expanding breadth:

`CSV/PostgreSQL -> immutable snapshot -> deep profile -> governed churn or regression plan -> validated preparation -> baseline and AutoML training -> MLflow registration -> BentoML batch/REST inference -> Evidently drift report`

Every phase must leave this path more complete and demonstrable. Optional connectors, distributed scale, feature stores, streaming, and broad infrastructure must not interrupt the critical path.

### 2.2 Recommended implementation shape

Use a modular control-plane application for the MVP, with separately executable workers and serving processes. Preserve the service boundaries from the architecture as code modules and contracts; do not deploy every logical service as an independent microservice at the beginning.

This gives the team:

- one authoritative transaction boundary for projects, versions, approvals, policies, and audit events;
- simpler local development and end-to-end testing;
- independent long-running data/ML jobs through Dagster and containers;
- a clean path to split high-load modules into services after real scaling evidence exists.

Initial deployable units:

1. `web`: Next.js guided product experience.
2. `api`: FastAPI control plane containing project, connector, profile, plan, run, registry, deployment, and monitoring modules.
3. `worker`: Dagster code location and isolated task images for ingestion, profiling, preparation, training, evaluation, scoring, and monitoring.
4. `serving`: BentoML model services built only from approved MLflow model versions.
5. Platform dependencies: PostgreSQL, S3-compatible object storage, MLflow, Dagster, and the staged security/observability services.

### 2.3 Planning assumptions

- The first design-partner use case is binary classification or regression; forecasting follows in the same MVP only after the tabular golden path passes its gate.
- MVP sources are CSV/Parquet upload and PostgreSQL. Other dlt connectors are added after the connector contract is stable.
- Scale bands S and M are required for MVP. Ray-based L-scale execution is validated after the single-node path is reliable.
- Batch prediction is delivered before online REST prediction.
- Deterministic planning works without an LLM. LLM-assisted explanations and proposals are optional enhancements behind the same schema.
- Developer environments use Docker Compose and local object storage. Kubernetes is introduced in staging during the deploy-and-operate phase.
- Exact dependency versions, licenses, and container digests are selected and pinned during Phase 0.

## 3. MVP boundary

### 3.1 Required MVP capabilities

- Organization-aware authentication and role-based project access.
- CSV/Parquet upload and PostgreSQL connection with credential references.
- Immutable source snapshot, ingestion manifest, checksum, schema, and source watermark.
- Deep profiling for schema, nulls, uniqueness, distributions, time semantics, candidate identifiers, relationships, PII hints, and leakage candidates.
- Guided objective definition for classification, regression, and a constrained initial multi-series forecasting flow.
- Versioned `PipelinePlan` with target, entity, as-of time, split, transformations, features, quality expectations, training budget, evaluation, deployment, and monitoring policy.
- Explicit data-use, prediction-design, and production-promotion approvals.
- Approved typed transformations using Polars/DuckDB.
- Great Expectations validation before prepared/features publication.
- Transparent baseline plus AutoGluon candidates under time and compute budgets.
- Time/group-aware validation and rolling-origin backtests where required.
- Experiment tracking, model cards, candidate/champion aliases, and rollback pointers in MLflow.
- Batch scoring and standard CPU REST inference using identical preprocessing and signature tests.
- Inference logging, data/prediction drift, delayed-label ingestion, and performance updates.
- Tenant-scoped audit trail and prediction-to-evidence lineage.
- Docker Compose developer setup, CI, Kubernetes staging deployment, metrics, alerts, backups, and basic runbooks.

### 3.2 Explicitly deferred

- Airbyte bundled into the product.
- Broad connector marketplace.
- Streaming and Kafka pipelines.
- Feast or another online feature store.
- General Spark/lakehouse execution.
- Fully automatic production promotion.
- General generated Python or arbitrary notebook execution.
- Unstructured media, causal inference, prescriptive optimization, and reinforcement learning.
- Advanced billing, marketplace packaging, and every enterprise governance integration.

### 3.3 MVP success measures

The MVP is successful only if all of the following are demonstrated:

- A non-ML user completes the golden path using the UI with no shell access.
- The same fixed run can be reproduced with the same inputs, plan, image, parameters, and seed.
- Known future/post-outcome columns in benchmark datasets are detected and block promotion.
- An approved model materially beats its retained baseline under a configured business metric.
- A batch and REST prediction resolve to data, plan, feature, model, deployment, and approval versions.
- A synthetic schema or drift incident triggers an alert and a delayed-label upload updates performance.
- Cross-tenant access attempts fail at API, database, object path, and worker identity layers.
- An interrupted job retries or resumes without mutating an existing immutable version.
- The standard benchmark model meets an agreed p95 latency target under documented payload and concurrency limits.

## 4. Proposed repository structure

```text
DEC/
  apps/
    web/                    # Next.js UI
    api/                    # FastAPI control plane
    worker/                 # Dagster definitions and job entry points
  packages/
    python/
      nunmai_domain/        # Entities, states, policies and domain services
      nunmai_contracts/     # Pydantic schemas, IDs and events
      nunmai_adapters/      # dlt, storage, MLflow, BentoML, Evidently, identity
      nunmai_operators/     # Approved preparation/feature operators
      nunmai_ml/            # Baselines, AutoML, evaluation and model cards
    typescript/
      api_client/           # Generated client and shared UI types
  pipelines/
    ingestion/
    profiling/
    preparation/
    training/
    evaluation/
    deployment/
    monitoring/
  contracts/
    openapi/
    jsonschema/
    events/
    examples/
  db/
    migrations/
    seeds/
  infra/
    compose/
    helm/
    argocd/
    observability/
  tests/
    contract/
    integration/
    end_to_end/
    ml_validation/
    security/
    performance/
    fixtures/
  docs/
    adr/
    product/
    runbooks/
  Memory/
```

The exact names may change during Phase 0, but the ownership boundaries must remain explicit.

## 5. Contracts that must exist before parallel implementation

### 5.1 Identity and version identifiers

Define opaque identifiers and uniqueness rules for organization, project, objective, source, dataset version, profile, plan version, run, feature version, experiment, model version, deployment revision, prediction, label batch, monitoring window, approval, and audit event.

Identifiers must not encode mutable names. Every stored object must include tenant scope, creation time, creator/service identity, schema version, and lifecycle state where applicable.

### 5.2 PipelinePlan schema

Version 1 must include:

- objective and business cost;
- source/dataset version and selected assets;
- entity keys, target, positive class, as-of column, observation window, and horizon;
- train/validation/test boundaries, grouping, seed, and leakage embargo;
- ordered typed operators with parameters, inputs, outputs, reversibility, and expected row impact;
- data-quality expectations with severity and failure behavior;
- feature definitions with availability time and lineage;
- baseline, candidate families, budgets, metrics, and constraints;
- evaluation thresholds, segment checks, calibration, uncertainty, and explainability;
- batch/online signature, latency goal, canary, and rollback policy;
- monitoring reference window, drift checks, label join, alerts, and retraining policy.

Schema rules:

- reject unknown operators and free-form executable code;
- make schema versions explicit and migratable;
- preserve every approved version immutably;
- compile the same preparation definition for training and inference;
- store rule evidence and user changes alongside the plan.

### 5.3 Adapter contracts

Create interfaces and contract tests for:

- source discovery and snapshot ingestion;
- object storage operations and immutable manifests;
- orchestration submission, status, retry, and cancellation;
- data-quality execution and result normalization;
- experiment/run logging and model registration;
- model packaging and deployment;
- drift/performance computation;
- identity, authorization, secrets, and audit emission.

### 5.4 Artifact layout

Use a tenant-scoped immutable convention such as:

```text
org/{org_id}/project/{project_id}/
  raw/{dataset_version}/
  profile/{profile_id}/
  prepared/{plan_version}/
  features/{feature_version}/
  experiments/{run_id}/
  models/{model_version}/
  monitoring/{deployment_id}/{window_id}/
```

Every artifact directory must contain a machine-readable manifest with checksums, schema version, source/input references, producing run, code image digest, parameters, and creation metadata.

### 5.5 Lifecycle state machines

Define and test allowed transitions for:

- project/objective status;
- dataset snapshot and profile status;
- plan draft, validated, approved, superseded, and rejected states;
- run queued, running, succeeded, failed, cancelled, and retrying states;
- model candidate, accepted, rejected, champion, and archived aliases;
- deployment requested, canary, active, degraded, rolled back, and retired states;
- retraining proposal requested, approved, executing, compared, promoted, and rejected states.

State changes must be idempotent, authorized, and audit-emitting.

## 6. Workstreams and ownership

| Workstream | Primary owner | Supporting roles | Main outputs |
| --- | --- | --- | --- |
| Product and UX | Product/solution lead | Frontend, ML | Guided journey, terminology, approval UX, acceptance scenarios |
| Control plane | Backend engineer 1 | Backend engineer 2 | API, domain state, metadata, approvals, audit, quotas |
| Data and workflows | Backend/platform engineer 2 | ML engineer 1 | Connectors, snapshots, Dagster, manifests, operators, quality gates |
| ML intelligence | ML engineer 1 | ML engineer 2 | Profiler, planner rules, validation, baselines, AutoML, evaluation |
| Serving and monitoring | ML engineer 2 | Platform, frontend | MLflow/BentoML, predictions, labels, Evidently, rollback |
| Product UI | Frontend engineer | Product, backend | Wizard, plan review, run comparison, deployment, monitoring |
| Platform and security | DevOps/SRE | Backend, QA/security | CI/CD, environments, identity, policy, secrets, telemetry, backups |
| Quality and release | QA/security | All owners | Test automation, threat tests, release evidence, runbooks |

Named ownership must be assigned at kickoff. Shared ownership without one accountable owner is not acceptable for a phase-gate item.

## 7. Twenty-week implementation roadmap

### Phase 0 - Foundation and executable contracts (Weeks 1-2)

Goal: make architectural decisions executable before feature teams diverge.

Deliverables:

- agreed MVP objective, design-partner scenario, benchmark datasets, and success thresholds;
- monorepo skeleton and development conventions;
- CI for formatting, linting, type checking, unit tests, secret scanning, dependency scanning, image scanning, and schema compatibility;
- Docker Compose baseline for API, web, PostgreSQL, object storage, Dagster, and MLflow;
- initial domain model, IDs, state machines, OpenAPI skeleton, and JSON Schema for `PipelinePlan`;
- ADRs for deployable units, tenant boundary, artifacts/versioning, adapters, orchestration, promotion, and minimum security topology;
- threat model, data classification model, and audit-event taxonomy;
- UX wireframes for connect, objective, plan review, run comparison, promotion, and monitoring;
- benchmark harness for correctness, leakage detection, reproducibility, and inference performance;
- dependency/version/license inventory and initial SBOM workflow.

Required ADRs:

1. ADR-001: modular control plane and deployable-unit boundaries.
2. ADR-002: identifier, artifact, manifest, and immutability conventions.
3. ADR-003: `PipelinePlan` ownership, schema versioning, and compilation.
4. ADR-004: tenant propagation and enforcement.
5. ADR-005: adapter interfaces and external-engine isolation.
6. ADR-006: approvals, audit events, and model-promotion policy.
7. ADR-007: local, staging, and production deployment topology.

Exit gate:

- A new developer can start the local stack from documented commands.
- Contract examples validate in CI.
- One synthetic project can be created through the API and its tenant-scoped audit event is stored.
- Benchmark datasets and expected leakage cases are versioned.
- Product, engineering, ML, platform, and security owners sign off on MVP boundaries.

### Phase 1 - Governed data prototype (Weeks 3-6)

Goal: turn CSV/PostgreSQL data into an approved, reproducible prepared dataset and retained baseline experiment.

Backend/data scope:

- organizations, users, projects, objectives, sources, credential references, dataset versions, profiles, plans, approvals, runs, tasks, and audit tables;
- CSV/Parquet upload and PostgreSQL discovery/test connection;
- dlt-backed snapshot adapter with source watermark, checksum, and ingestion manifest;
- tenant-scoped object paths and signed access;
- Polars/DuckDB profiler with exact-versus-sketch thresholds;
- deterministic type, target, split, leakage, and preparation rules;
- typed operator registry for parsing, filtering, deduplication, missing values, encoding, joins, and basic feature generation;
- Great Expectations compilation and pre/post-transform validation;
- Dagster jobs for snapshot, profile, plan validation, preparation, and baseline training;
- MLflow run logging with dataset, plan, code image, parameters, metrics, and artifacts.

Frontend scope:

- sign-in shell and project list;
- source connection/upload and asset selection;
- profile summary with warnings and PII masking;
- objective wizard for entity, target, positive class, time semantics, split, metric, and exclusions;
- plan diff/review and explicit approval;
- run progress, logs, and baseline result.

Tests:

- connector contract and idempotent snapshot tests;
- profile fixtures for dirty types, high cardinality, missingness, duplicates, times, IDs, and PII patterns;
- future/post-outcome leakage fixtures;
- operator property tests and training/inference parity tests;
- tenant-context tests at API, database, object-key, and worker levels;
- failed/retried job tests proving immutable outputs are not corrupted.

Exit demonstration:

Upload a 200-column, 200k-row benchmark dataset, produce a rich profile and leakage report, approve a versioned churn/regression plan, reproduce the prepared dataset, and retain a baseline MLflow experiment.

### Phase 2 - Governed AutoML and batch value (Weeks 7-12)

Goal: compare defensible candidates, select an acceptable model, and generate traceable batch predictions.

Tabular scope:

- classification and regression baselines;
- AutoGluon training adapter with per-tenant time, CPU/GPU, memory, candidate, and cost budgets;
- stratified, group-aware, and time-aware split policies;
- untouched final test set and versioned split manifests;
- primary/secondary metric calculation, business-threshold analysis, calibration, confidence/variation, and segment checks;
- SHAP global/local explanations with identifier/post-outcome dominance checks;
- candidate comparison, acceptance thresholds, and no-go outcome;
- generated model card with intended use, data period, metrics, limitations, risks, owner, and approvals;
- MLflow model version, signature, environment, artifacts, and candidate alias;
- batch-prediction job with prediction ID, event/entity keys, timestamps, model/deployment version, and output manifest.

Forecasting scope, after the tabular gate:

- constrained multi-series objective with item ID, timestamp, target, horizon, and known/past covariates;
- frequency/gap checks and forecastability diagnostics;
- seasonal-naive baseline and AutoGluon TimeSeries candidates;
- rolling-origin backtests, bias by horizon/series, probabilistic intervals, and coverage checks;
- batch forecast output only; online forecasting is deferred unless a design partner requires it.

Frontend scope:

- experiment leaderboard with validation context, not metrics alone;
- baseline-versus-candidate comparison;
- segment, calibration, forecast, and explanation views;
- model-card review and candidate acceptance;
- batch scoring setup, progress, download, and lineage view.

Exit gate:

- A tabular candidate beats the retained baseline by an agreed materiality threshold and passes all policy checks.
- Known leakage benchmark cases are blocked.
- The selected model has a complete model card and MLflow lineage.
- Batch predictions are reproducible and traceable to all evidence versions.
- Forecasting support is included only if its baseline, backtest, and interval tests pass; otherwise it becomes the first post-MVP item without delaying tabular delivery.

### Phase 3 - Deploy and operate (Weeks 13-16)

Goal: promote an approved champion, serve it safely, observe it, and roll it back.

Scope:

- promotion policy service and candidate/champion/archived alias rules;
- BentoML build from approved MLflow version with preprocessing and signature tests;
- batch package parity and standard REST prediction endpoint;
- canary revision, health checks, smoke tests, load test, promotion, rollback, and retirement;
- Kubernetes staging namespaces for control, workers, and serving;
- Keycloak integration, tenant/role claims, and scoped service identities;
- OPA authorization for lifecycle-changing and privileged actions;
- OpenBao references and short-lived worker/source credentials;
- OpenTelemetry traces and correlation IDs across API, Dagster jobs, predictions, and audit events;
- Prometheus service/job metrics, Grafana dashboards, and Alertmanager routing;
- inference event/aggregate logging with privacy policy and sampling controls;
- Evidently reference/current windows for schema, quality, input, and prediction drift;
- delayed-label endpoint and label contract validation;
- champion rollback and synthetic incident demonstration.

Exit demonstration:

Promote a champion, create a canary, pass signature/load checks, serve REST predictions, resolve a prediction to all evidence, roll back to the prior revision, inject drift, raise an alert, upload labels, and create a retraining proposal.

### Phase 4 - Beta hardening and design-partner release (Weeks 17-20)

Goal: prove the product can be safely operated for real users.

Scope:

- tenant quotas, run budgets, cancellation, concurrency controls, and cost accounting;
- audit completeness validation for all privileged and lifecycle-changing operations;
- backup, restore, retention, deletion, and disaster-recovery tests;
- dependency locks, SBOM, license report, CVE remediation, image signing/attestation, and admission rules;
- cross-tenant penetration tests and default-deny network-policy verification;
- load, soak, retry, failover, and storage-failure tests;
- API/UI accessibility and guided-flow usability testing;
- support runbooks for source failures, stuck jobs, model rollback, drift alerts, secret rotation, backup restore, and tenant incidents;
- release documentation, API/SDK examples, admin guide, user guide, and known limitations;
- design-partner onboarding, telemetry review, feedback triage, and go/no-go decision.

Exit gate:

- All required MVP success measures pass in staging.
- No unresolved critical security, data-loss, cross-tenant, or promotion-safety defect remains.
- SLO measurement is documented and benchmarked.
- Restore and rollback exercises pass.
- Product owner, engineering, ML, security, and operations approve the beta release evidence.

## 8. First two-week backlog

### Week 1

1. Confirm the design-partner objective and choose one primary classification/regression benchmark plus leakage and drift variants.
2. Assign named owners and agree on team availability.
3. Approve MVP required/deferred scope and phase-gate authority.
4. Write ADR-001 through ADR-004.
5. Establish the monorepo skeleton, branch/review rules, formatting, linting, typing, and test conventions.
6. Create CI pipelines for Python, TypeScript, schemas, secrets, dependencies, and container definitions.
7. Draft domain entities, state machines, identifier rules, and tenant-context propagation.
8. Draft `PipelinePlan` v1 JSON Schema/Pydantic model with valid and invalid examples.
9. Create first UX wireframes for connection, objective definition, plan approval, and run result.
10. Start threat modelling for data ingestion, generated plans, workers, model artifacts, serving, and tenant isolation.

### Week 2

1. Complete ADR-005 through ADR-007.
2. Define adapter protocols and contract-test fixtures.
3. Define artifact paths, manifests, checksums, immutability, retention, and deletion behavior.
4. Define approvals, promotion policy, audit-event schema, and event correlation.
5. Create the initial PostgreSQL schema and migration strategy.
6. Start the Docker Compose development topology.
7. Create FastAPI health, project-create, and audit-event skeleton endpoints.
8. Create the Next.js application shell and generated API-client workflow.
9. Add benchmark datasets, expected results, leakage cases, and performance-test method.
10. Produce dependency/version/license inventory and record exceptions requiring legal review.
11. Run the Phase 0 exit demo and record accepted changes to the baseline.

## 9. Testing and release evidence

### 9.1 Test layers

- Unit tests: domain rules, schemas, operators, metrics, policies, and state transitions.
- Schema tests: forward/backward compatibility, invalid examples, API client generation, and migration behavior.
- Adapter contract tests: every engine implementation must pass the Nunmai interface suite.
- Integration tests: PostgreSQL, object storage, dlt, Dagster, Great Expectations, MLflow, BentoML, and Evidently.
- End-to-end tests: golden path through UI and API, including approvals, failure, retry, rollback, labels, and drift.
- ML validation tests: leakage, split correctness, baseline retention, reproducibility tolerance, calibration, intervals, segments, and training-serving parity.
- Security tests: authentication, authorization, tenant isolation, object-key access, secret exposure, unsafe plan/operator rejection, network egress, and audit completeness.
- Performance tests: profiling/training routing, API load, batch throughput, REST latency, queue age, resource limits, and cost.
- Resilience tests: worker termination, retry, duplicate request, partial artifact, database restart, object-store failure, and rollback.

### 9.2 Required evidence per release candidate

- immutable build and image identifiers;
- dependency lock and SBOM;
- schema/contract compatibility report;
- test results by layer;
- benchmark and SLO report;
- security and license findings with accepted exceptions;
- database migration and rollback result;
- backup/restore and model rollback result;
- open-risk list and named approvers.

## 10. Definition of done

A story is done only when:

- acceptance behavior is demonstrated;
- tests cover success, rejection, authorization, idempotency, and relevant failure paths;
- tenant context, audit events, metrics, and correlation IDs are implemented;
- API/schema and user documentation are updated;
- migrations and rollback behavior are defined where state changes;
- no secret or raw sensitive data is written to logs or AI context;
- artifacts include manifests and lineage pointers;
- the feature works in the supported local or staging environment;
- the accountable owner accepts the result.

An epic or phase is not complete merely because its code is merged; its exit demonstration and release evidence must pass.

## 11. Critical path and dependencies

The critical path is:

`domain/version contracts -> snapshot and artifact contract -> profile/objective -> PipelinePlan and approval -> preparation parity -> validation and baseline -> AutoML evaluation -> registration/promotion -> serving -> prediction/label contract -> monitoring and retraining proposal`

Dependencies that can block the critical path:

- no agreed design-partner objective or representative data;
- unresolved target/as-of semantics;
- unstable `PipelinePlan` or artifact identifiers;
- attempting broad connectors before snapshot contracts stabilize;
- introducing Kubernetes/security complexity before the local vertical slice works;
- measuring candidate success without an agreed baseline and business threshold;
- serving before training/inference preprocessing parity is tested;
- monitoring without prediction IDs and a usable delayed-label contract.

## 12. Risk controls

| Risk | Early indicator | Control | Owner |
| --- | --- | --- | --- |
| MVP scope expands | New engines/connectors enter an active phase without gate need | Golden-slice change control; defer-list review | Product lead |
| Weak or unavailable labels | Objective cannot define prediction time or label delay | Feasibility/no-go workflow and label contract | Product + ML |
| Leakage creates false success | Random split or post-outcome fields dominate | Time-aware rules, benchmark traps, promotion blocker | ML lead |
| Plans are unsafe or invalid | Free-form logic or unsupported operators appear | Typed schema, operator allowlist, policy validation | Backend + ML |
| Tool integration becomes product coupling | Engine-specific IDs leak into public API | Nunmai adapter and normalized contract tests | Architecture owner |
| AutoML cost grows | Run duration/candidate count exceeds budget | Tenant budgets, early stopping, sample-first, cost metrics | ML + SRE |
| Tenant boundary fails | Tenant supplied in request body controls access | Token-derived context, RLS, scoped paths/jobs, tests | Security owner |
| Reproducibility fails | Artifacts lack checksums/image/seed | Immutable manifests and lineage gate | Data/platform |
| OSS license exposure | Unreviewed component is distributed | Locks, SBOM/license CI, legal exception process | Release owner |
| Operations arrive late | No rollback/restore evidence by Week 16 | Phase 3 gate and scheduled game days | SRE |

## 13. Decision and change control

The architecture DOCX remains the product baseline. This implementation plan adds a practical sequencing recommendation, particularly the modular control-plane deployment and tabular-first gate.

Changes that require an ADR and product/engineering approval:

- adding an MVP prediction task or source type;
- adding a new infrastructure engine or deployable service;
- changing tenant isolation, approval, audit, artifact, or promotion rules;
- allowing new generated-code or data-movement behavior;
- weakening a required acceptance gate;
- changing the golden slice or delaying its demonstration.

The plan should be reviewed at the end of every phase. Updates must record the reason, impact on critical path, owner, and revised acceptance evidence.

## 14. Open decisions for kickoff

1. Which design-partner business objective and dataset will be the primary golden-path benchmark?
2. Is the first beta hosted SaaS, customer-managed, or hosted-first with customer-managed packaging deferred?
3. Which regions, data-residency rules, and compliance expectations apply to the first beta?
4. What exact materiality threshold must AutoML beat over the baseline for the primary use case?
5. Is initial forecasting mandatory for the beta gate or acceptable as the first post-beta capability if tabular work consumes the budget?
6. Which roles can approve data use, prediction design, candidate acceptance, production promotion, and retraining?
7. Will any external LLM receive sanitized metadata during beta, or will planning remain deterministic/local-only?
8. What payload size, concurrency, model size, and hardware define the initial p95 inference target?
9. Who are the named workstream owners, and what percentage of their time is committed for 20 weeks?

Unanswered items must use conservative defaults and remain visible in the risk log; they must not be silently assumed in production-sensitive behavior.

## 15. Immediate next action after plan approval

Start Phase 0 with a two-hour scope and ownership workshop, then create ADR-001, ADR-002, and the first `PipelinePlan` schema draft in parallel. The first end-of-week goal is not a feature demo; it is a validated contract package and a running local skeleton that prevents later teams from inventing incompatible identifiers, artifacts, states, and engine integrations.

