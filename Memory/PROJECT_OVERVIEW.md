# Nunmai Project Overview

## One-sentence definition

Nunmai is an almost human-free, governed predictive engine that turns structured business data into trustworthy predictions. It abstracts and automates the underlying data-engineering and predictive-machine-learning work, while retaining human involvement only for business intent, sensitive approvals, exceptional ambiguity, and high-risk production decisions.

At the product surface, a user should mainly describe the business outcome, connect or authorize the data, review important findings, and approve sensitive actions. Nunmai should plan and execute the technical work beneath that surface.

## The problem we are solving

Organizations often have useful data in CSV files, PostgreSQL databases, and operational systems, but producing a dependable predictive model normally requires data engineers, data scientists, ML engineers, security reviewers, and operations staff. Existing AutoML tools can train models, but training alone does not solve the harder production questions:

- Was the correct data used, and can it be reproduced?
- Did future or post-outcome information leak into training?
- What exactly is the prediction objective and prediction time?
- Does the model materially beat a simple baseline?
- Who approved the data use, prediction design, and production release?
- Can every prediction be traced to its data, preparation plan, model, deployment, and approval?
- Is the model still reliable after data and business behavior change?
- Can one customer's data ever be exposed to another customer?

The product therefore addresses the gap between a promising experiment and a prediction system that a business can understand, approve, operate, audit, and trust.

## The solution we are building

Nunmai guides a user through one controlled lifecycle:

1. Connect a CSV/Parquet file or PostgreSQL source.
2. Create an immutable, checksummed snapshot of the selected data.
3. Profile the data for types, quality, identifiers, time behavior, PII hints, and leakage risks.
4. Define the business objective: what to predict, for which entity, at what time, over what horizon, and how success is measured.
5. Compile a versioned `PipelinePlan` containing the approved split, preparation, feature, training, evaluation, deployment, and monitoring rules.
6. Require the configured human approvals before sensitive stages proceed.
7. Train a transparent baseline and budget-limited AutoML candidates.
8. Evaluate candidates for leakage, stability, calibration, segments, explainability, latency, and improvement over the baseline.
9. Register and promote an approved champion model while retaining a rollback pointer.
10. Produce batch predictions first, then online REST predictions using the same preprocessing contract.
11. Monitor service health, data drift, prediction drift, delayed labels, performance, and cost.
12. Keep an audit trail that can reconstruct why any production prediction was made.

## What Nunmai automates beneath the abstraction

The data-engineering layer includes source discovery, schema inference, immutable ingestion, data-quality checks, profiling, type normalization, deduplication, missing-value handling, joins, time alignment, feature preparation, dataset versioning, lineage, retry, and reproducible publication.

The predictive layer includes objective interpretation, task detection, target and leakage validation, split strategy, baseline selection, feature policy, budgeted model search, training, evaluation, explainability, registration, scoring, deployment packaging, drift monitoring, delayed-label evaluation, retraining proposals, and governed challenger comparison.

The user should not need to choose engines, write pipelines, select algorithms, or operate ML infrastructure for ordinary supported cases. Expert controls remain available when the system reports ambiguity or policy requires review.

"Almost human-free" does not mean silently autonomous in every situation. Humans remain responsible for defining the business outcome, confirming ambiguous semantics, authorizing data use, accepting material risk, and approving production promotion according to policy. Nunmai automates execution and evidence; it does not invent business truth or bypass accountability.

## Intended users

- Business analysts, operations teams, and domain experts who need predictions but should not need to write ML code.
- Data scientists and ML engineers who need inspectable controls, reproducible evidence, and expert overrides.
- Security, risk, compliance, and platform teams that need tenant isolation, approvals, lineage, auditability, rollback, and operational evidence.

## A concrete example

For customer churn, a user supplies historical customer data and defines: "Predict which active customers are likely to leave in the next 30 days."

Nunmai determines the valid prediction cutoff, warns about fields such as cancellation date that reveal the future, builds a reproducible preparation plan, trains a simple baseline and stronger candidates, compares them using an agreed business metric, asks the appropriate people to approve the result, generates customer-level batch scores, and later checks whether real churn outcomes and incoming data still match the model's assumptions.

## What makes Nunmai different

Nunmai is not simply a model-training screen, a generic chatbot, or an unrestricted notebook platform. Its product value is the governed path surrounding the model:

- deterministic planning works without an LLM;
- generated operations are restricted to typed, approved operators rather than arbitrary production Python;
- data, plans, artifacts, approvals, models, deployments, and predictions are versioned and traceable;
- known leakage and policy failures block promotion rather than appearing only as warnings;
- tenant isolation is enforced at API, database, object-path, and workload boundaries;
- retraining creates a new governed candidate and never silently replaces the production champion.

## First MVP proof

The first complete proof is deliberately narrow:

`CSV/PostgreSQL -> immutable snapshot -> profile -> governed classification or regression plan -> preparation -> baseline and AutoML training -> model registration -> batch prediction -> REST serving -> drift report`

The MVP is successful when a non-ML user completes that path in the UI, the run is reproducible, leakage traps are blocked, the selected model beats its baseline, predictions resolve to complete lineage, cross-tenant tests fail safely, drift is detected, and rollback works.

## Are we currently on the correct path?

Yes, with an important delivery warning.

The work is aligned with the approved plan and has entered the tabular part of Phase 2 plus important Phase 3 boundaries. A tenant-scoped CSV request now becomes an immutable staged source, real Parquet snapshot, deterministic profile, approval-gated binary-classification plan, approved prepared dataset, retained logistic baseline, and governed AutoGluon candidate comparison. Accepted candidates can produce parity-validated non-traffic BentoML packages. Validated packages support durable batch submissions with append-only attempts, retry/cancellation/reconciliation, immutable Parquet output, deterministic prediction IDs, and complete lineage. Delayed binary labels now produce aggregate Evidently drift and performance reports; controlled threshold breaches create immutable typed alerts and a proposal-only retraining review. A separate ML reviewer can request a shared-window candidate comparison whose requirements are frozen without gaining execution authority. A distinct operations approver can then authorize one bounded training and comparison run; the approved preparation remains the only training source and the monitoring window is evaluation-only. A passing challenger can be explicitly nominated by that operations actor and independently accepted or rejected by an ML reviewer. An accepted retrained challenger can now produce its own exact-byte-cloned, parity-validated immutable package, while promotion, champion changes, traffic, and automatic execution remain unauthorized. Exact artifacts left by a losing delayed-label publication are retained for at least 24 hours and then resolved through append-only, reference-checked, fingerprint/ETag-guarded orphan sweeping. The guided web surface covers candidate review, durable batch scoring, monitoring, alert evidence, retraining review, retained comparison results, and retrained-challenger acceptance. The repository also has seven ADRs, governance/security contracts, benchmark and supply-chain gates, forced-RLS PostgreSQL persistence, signed S3 storage, Dagster and MLflow boundaries, generated API contracts, CI foundations, and automated tests.

However, Nunmai is not yet a complete predictive product. The local Compose profile through migration 0021, cross-tenant RLS, signed SeaweedFS operations, Dagster control plane, and MLflow REST transport have live runtime evidence. The pinned Evidently Linux/AMD64 image builds and runs its two real presets without network access. The compatible AutoGluon/BentoML/Dagster scoring image is also hash-locked, loaded in Compose, and proven through both `/v1/predict` parity and a fresh durable PostgreSQL/S3/Dagster batch. Delayed labels can arrive as concurrency-safe disjoint increments, and monitoring aggregates their immutable chain. The distinct-actor retraining execution, challenger-versus-incumbent comparison, retrained-candidate acceptance, accepted-retrained packaging, and guarded artifact-orphan deletion all pass live PostgreSQL/SeaweedFS persistence and RLS checks. All three worker release workflows and the governed BentoML packager workflow exist, but none has run or received named-owner approval; release eligibility therefore remains false. Production promotion/champion aliases, active deployment, calibration/stability/segment evaluation, SHAP, and the remaining guided lifecycle screens are not implemented. The following foundation and product items remain incomplete:

- one agreed design-partner business objective and representative benchmark dataset;
- production inference SLO assumptions and a representative design-partner benchmark beyond the synthetic engineering fixture;
- practical UX wireframes for the complete golden path;
- executed and owner-reviewed worker/package SBOM, license, vulnerability, digest, signature, and attestation evidence;
- staging identity/policy, backup/restore, signed-image, and end-to-end serving evidence.

The main risk is now closing the external release gates and turning the proven batch runtime into release-grade signed provenance and automated operations. Production identity/policy, champion deployment/canary/rollback, serving SLO evidence, and the complete guided journey also remain open. Broad connectors, distributed execution, streaming, and other optional systems remain deferred.

## Current recommended direction

1. Execute and owner-review the AutoGluon, batch-scoring, Evidently, and BentoML packager release workflows without changing eligibility before approval.
2. Define the champion/promotion, deployment, canary, rollback, identity/OPA, and serving-SLO boundaries.
3. Select and freeze the first business objective and representative benchmark data, then add its acceptance evidence to the completed synthetic engineering gate.
4. Complete the guided customer journey and perform visual, responsive, interaction, and accessibility QA in the final phase.

This keeps the current safety work useful while shifting the project toward visible, testable customer value.
