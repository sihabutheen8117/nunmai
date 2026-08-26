# Governed AutoGluon Candidate Slice

Status: implemented development vertical slice

## Purpose

This slice searches for one budget-constrained tabular candidate against the
approved prepared dataset and compares it with the frozen logistic baseline.
Candidate acceptance is now implemented as a separate immutable review and state
transition; packaging and deployment remain outside this slice.

## API

- `POST /v1/projects/{project_id}/preparations/{preparation_run_id}/candidate`
  trains or returns the one retained candidate finalization for that baseline.
- `GET /v1/projects/{project_id}/candidate-experiments` lists tenant-scoped
  immutable candidate manifests.

Both routes require tenant context. The POST requires an `Idempotency-Key`. One
baseline can have only one candidate finalization in this first slice.

## Selection and finalization

The worker's `fit_select` boundary receives feature names, training features and
labels, validation features and labels, a deterministic seed, an allowlist, and a
resource budget. It cannot receive the test partition. AutoGluon uses explicit
training and tuning frames with bagging, stacking, and dynamic stacking disabled.
After selection, Nunmai obtains probabilities for train, validation, and test,
selects the business-cost threshold on validation, and evaluates test once.

The candidate manifest binds:

- approved plan, prepared manifest, every partition checksum, baseline manifest,
  baseline model, code image identity, engine version, and random seed;
- the selected model and validation-only leaderboard;
- train/validation/test aggregate metrics and validation/test baseline deltas;
- time, estimated cost, CPU, GPU, model-count and AutoGluon memory soft-limit evidence;
- model bundle, signature, metrics, leaderboard, feature importance, and model
  card checksums;
- whether the result was nominated or retained as no-go evidence.

Raw rows, entity identifiers, labels, and prediction vectors are not logged to
MLflow. Nunmai immutable evidence remains authoritative; MLflow stores safe
aggregate metrics, parameters, lineage hashes, and the final manifest fingerprint.

## Nomination gates

Nomination requires all of the following:

1. validation ROC AUC beats the frozen baseline by the plan's materiality
   threshold;
2. test ROC AUC confirms baseline improvement when required by the plan;
3. observed validation inference latency satisfies the plan limit;
4. observed training time stays within the plan/platform budget;
5. feature-importance evidence is available.

The development cost estimate is deterministic evidence, calculated from observed
wall time and the recorded CPU/GPU hourly rates. It is a policy gate, not a cloud
provider invoice.

Passing creates a `candidate` model version plus a pending
`candidate_acceptance` request requiring an independent ML reviewer. Failing any
gate retains the model as `registered` with explicit no-go reasons and no approval
request.

## Runtime boundary

The control plane imports no pandas or AutoGluon modules. The real adapter lazy
loads AutoGluon only inside a candidate worker. The pinned engine target is
`autogluon.tabular` 1.6.1 with GBM, CatBoost, and XGBoost families, on Python 3.12
or 3.13. Unit tests exercise the worker protocol with a deterministic conformance
trainer and verify the real adapter's controlled unavailable-runtime behavior.
The isolated worker additionally resolves the real engine and all three approved
families outside the control-plane dependency graph.

Before exporting the model ZIP, the adapter uses AutoGluon's deployment-clone
operation to retain only the selected model and its dependencies and remove cached
training/validation data and artifacts not required for prediction.

The manifest calls reproducibility `seeded_best_effort`: each allowed model family
receives the approved plan seed, but a wall-clock AutoML budget and differences in
hardware or native libraries can still change which training jobs finish.

The worker now has a fully resolved hash-locked Linux/Python 3.13 dependency graph,
a digest-pinned non-root image, container CPU/memory limits, static policy
validation, and a live-engine fixture. The fixture passed on the available Python
3.12 runtime. Linux container acceptance, worker-specific SBOM/license review,
vulnerability policy, and signed image provenance remain mandatory release gates;
see `AUTOGLUON_WORKER_RUNTIME.md`.

## Persistence and audit

Migration `0007_candidate_experiments.sql` adds append-only, forced-RLS candidate
evidence with foreign keys to the baseline, prepared dataset, plan, model version,
and optional acceptance approval. Publication atomically inserts the model,
approval request when nominated, experiment manifest, and chained
`model.registered`, `model.nominated`, and `approval.requested` events.

## Next boundary

Candidate acceptance is documented in `CANDIDATE_ACCEPTANCE_SLICE.md`. The
accepted-only BentoML package contract, raw-input transformer compiler, parity
gates, persistence, and API are now implemented in `BENTOML_PACKAGE_SLICE.md`.
The real Linux Bento/image and live-service acceptance plus both workers'
supply-chain gates remain required before production promotion.
