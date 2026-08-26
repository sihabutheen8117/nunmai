# DEC / Nunmai Current State

Last updated: 2026-08-26 (Asia/Calcutta)

## Purpose

This is the compact startup context. Keep current facts here and chronological detail in `Memory/PROJECT_MEMORY.md`; route planning sources through `Project Details and Plans/INDEX.md`.

## Product and delivery direction

Nunmai is a governed predictive-intelligence platform that turns structured business data into traceable predictions. It automates supported data-engineering and predictive-ML execution while retaining human responsibility for business meaning, sensitive data use, genuine ambiguity, candidate acceptance, and production decisions.

The delivery strategy remains one contract-first golden path:

`CSV/PostgreSQL -> immutable snapshot -> profile -> approved plan -> prepared data -> baseline/AutoML -> accepted package -> batch/REST inference -> monitoring -> governed retraining`

Use FastAPI, Next.js, isolated Dagster workers, and separate BentoML serving. Keep deterministic planning functional without an LLM; deliver tabular classification/regression and batch value before broader connectors, distributed execution, or streaming.

## Current implementation state

- Working whole-project estimate: approximately 60% complete as of the latest product checkpoint.
- The API and contracts cover tenant-scoped projects; immutable CSV/Parquet and PostgreSQL snapshot definitions; profiling; approval-gated binary-classification planning; deterministic preparation; a retained logistic baseline; budgeted AutoGluon candidates; immutable candidate acceptance; accepted-only BentoML packaging; durable batch scoring; incremental delayed labels; cumulative monitoring; typed alerts; retraining proposal review; bounded retraining execution/comparison; and explicit nomination plus independent terminal acceptance of a passing retrained challenger.
- PostgreSQL has 21 forward-only migrations. Migrations 0019-0021 are live and checksum-idempotent; forced RLS and explicit application-role grants are verified through the new artifact-orphan candidate/resolution ledger.
- Local Compose runs PostgreSQL, authenticated SeaweedFS, Dagster web/daemon, MLflow, and the batch worker. Signed S3 operations, Dagster execution, MLflow REST, cross-tenant RLS, durable scoring, incremental labels, bounded retraining comparison, independent challenger acceptance, and accepted-retrained packaging all have live local evidence.
- Isolated hash-locked AutoGluon, Evidently, and batch-scoring worker definitions exist. The latest locally verified scoring image ID is `sha256:ae3067fcaa5f9aed61dea1f90823242aaf8b60d3bfbfc13ae02216a9cd6dbbfb`; it is development evidence, not release provenance.
- All three workers and the BentoML packager have fail-closed GHCR workflows for digest-only acceptance, SBOM/license and vulnerability evidence, Cosign verification, and attestations. Release actions are full-SHA pinned, required artifact-metadata authority is explicit, and Evidently retains image/signature evidence. No release workflow has run or received owner approval, so all remain ineligible.
- Guided web workspaces cover candidate review, batch scoring, monitoring, retraining proposal review, comparison results, and retrained-challenger nomination/acceptance. Production identity, champion promotion, active traffic, and a complete end-to-end guided customer journey are not finished.
- No production action is implied by candidate acceptance, package validation, a retraining proposal, proposal approval, or a passing retrained challenger. Each later authority remains a separate explicit policy boundary.
- Accepted-retrained-model packaging is closed: its immutable manifest/service exact-clones the challenger bytes, validates serving parity, persists migration-0019 evidence through in-memory/PostgreSQL adapters, exposes package/list APIs, and keeps promotion, champion aliases, and traffic contract-enforced unauthorized. The full live comparison-to-package lifecycle, exact replay, tenant hiding, and forced RLS pass against local PostgreSQL/SeaweedFS.
- Immutable-object retention/orphan sweeping is complete and live-verified. Exact URI+SHA candidates and resolutions are append-only and tenant-scoped; a minimum 24-hour grace period, explicit repository reference check, fingerprint-checked local deletion, ETag-guarded S3 deletion, generic partial/staging source contracts, losing delayed-label publication registration, and a bounded operator sweep are implemented. Only the delayed-label race is wired automatically; new producers must add complete authoritative reference checks first.

## Latest verification baseline

The 2026-08-26 backend/release/retention checkpoint passes:

- 219 Python tests collect: 215 pass and four opt-in integrations skip in the default run;
- 35 focused retention/store/repository/migration and 11 worker/release checks;
- 57 JSON Schemas plus OpenAPI and TypeScript declarations, byte-stable on regeneration;
- Python compilation, topology, data-safety, benchmark, supply-chain, all three worker integrity gates, and the BentoML packager release validator;
- both TypeScript checks and the optimized Next.js 16.3.2 build.

The seven-service Compose stack passes all four opt-in integrations live. The authoritative worker revision is `2e90b7e91befbf1f5d4bef7d2bf890414e2ed6c8`; authenticated Git SSH/REST work. CI run `32950082804` passes Python, web, AutoGluon, and both remaining workers' build/acceptance paths, then fails only on 36 unfixed Debian findings (31 HIGH, 5 CRITICAL); Python findings are zero without suppressions. The release decision packet shows official Python/Trixie still leaves 16 unfixed findings with three critical, while Google distroless leaves 16 unfixed HIGH findings and changes Python 3.13.15 to 3.13.5. No simple base swap passes the gate. Sihabutheen Haq is the named project maintainer and release owner; the security path and five license reviews remain unresolved. No release workflow has run; eligibility stays false. Browser QA remains final-phase work.

Retention is closed through checksum-current migrations 0020/0021, forced RLS, guarded live deletion, regenerated contracts, refreshed worker fingerprints, full regression, and product documentation. It is orphan cleanup, not legal retention or production scheduling.

## Next work, in priority order

1. Complete `docs/product/RELEASE_GATE_DECISION_PACKET.md`: select the governed security path and decide the five license groups; only then dispatch/review the four release workflows without changing eligibility before approval.
2. Continue champion/promotion policy, deployment/canary/rollback, production identity/OPA, staging evidence, and serving SLO validation.
3. Complete the guided customer journey and perform browser QA only in the final phase.

## Open product dependencies and risks

- Select the first design-partner objective and representative dataset.
- Confirm deployment model, region/residency, compliance expectations, approver ownership, and team availability.
- Define representative payload, concurrency, model/hardware, latency target, and materiality threshold.
- Resolve the pending security decision and legal reviews under the named release owner's coordination.
- Preserve the golden-slice gate; broad connectors, Ray, streaming, and optional infrastructure remain deferred unless an acceptance test requires them.
- The architecture diagram's lifecycle arrows and phase naming remain known documentation corrections when that source is next revised.

## Context routing

- Read `Project Details and Plans/INDEX.md` at startup.
- Read `Project Details and Plans/Nunmai_Master_Implementation_Plan.md` only for roadmap, scope, phase gates, workstreams, critical-path, or change-control questions.
- Read `Project Details and Plans/Nunmai_Predictive_Platform_Final_Architecture (1).docx` only when the approved architecture source, diagrams, full technology rationale, or source-specific wording is required.
- Read `Memory/PROJECT_MEMORY.md` only for targeted historical evidence not captured here.
