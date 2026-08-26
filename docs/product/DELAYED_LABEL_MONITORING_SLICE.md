# Delayed-Label Monitoring Slice

Status: incremental immutable labels, cumulative monitoring, and downstream
typed alert/retraining-proposal evidence implemented; Linux release evidence pending

## Purpose

This slice closes the first prediction-to-outcome loop. It accepts delayed binary
labels only for prediction IDs retained in one successful batch, stores each
disjoint arrival in tenant-scoped immutable Parquet, creates cumulative aggregate
reference/current drift and performance evidence, and preserves a native
Evidently snapshot behind the artifact boundary.

It does not authorize retraining, promotion, rollback, or production traffic.

## API and contracts

- `POST /v1/projects/{project_id}/batch-predictions/{batch_job_id}/labels`
  accepts an exact UTF-8 CSV with `prediction_id`, `observed_label`, and
  timezone-aware `observed_at` columns.
- Label values are restricted to `0` or `1`; IDs must be unique and must resolve
  to the exact completed prediction output. Unknown, duplicate, malformed, or
  cross-tenant IDs fail closed.
- `GET /v1/projects/{project_id}/label-batches` and the item endpoint expose
  aggregate evidence and lineage, never prediction IDs or label values.
- `POST /v1/projects/{project_id}/label-batches/{label_batch_id}/monitoring-reports`
  creates one immutable report from the exact package, prepared test reference,
  current scored input, prediction output, and label batch.
- Every new label batch carries an append-only sequence number, exact predecessor
  ID/fingerprint, per-increment coverage, and cumulative coverage. IDs already
  present in an earlier increment fail closed.
- The report aggregates the complete immutable label chain through the selected
  increment and exposes PSI feature drift, positive-prediction-rate drift,
  cumulative label coverage, confusion counts, and current/reference ROC AUC, PR
  AUC, Brier score, log loss, and accuracy. Both label classes are required across
  the cumulative window.

Contract version `1.1.0` adds the sequence and label-chain fields. Version `1.0.0`
manifests retain their original serialization and fingerprints, so immutable
historical evidence remains readable and byte-verifiable.

## Privacy and lineage

The canonical label artifact lives under
`monitoring/{deployment_id}/labels/{label_batch_id}/labels.parquet`. The native
engine snapshot and report manifest live under
`monitoring/{deployment_id}/reports/{monitoring_report_id}/`. S3-compatible writes
use the existing signed conditional-create adapter.

Database and API payloads retain only counts, coverage, metric values, drift
scores, timestamps, hashes, opaque IDs, and lineage. They do not retain raw input
rows, prediction probabilities, prediction IDs, or label values. A private
forced-RLS table stores tenant/project/job-bound SHA-256 membership commitments,
not prediction IDs, solely to enforce disjointness. Typed
`label.batch_ingested` and `monitoring.report_created` audits chain from batch
completion through label ingestion to report creation.

Migration `0012_delayed_labels_monitoring.sql` adds append-only, forced-RLS label
and report tables linked to the exact prediction, package, model, project, and
tenant. Migration `0013_incremental_delayed_labels.sql` replaces the one-batch
constraint with a unique per-prediction sequence and a forced-RLS membership
table. PostgreSQL takes a transaction-scoped advisory lock for each tenant/project/
prediction batch, then verifies predecessor/cumulative evidence and inserts all
commitments atomically. The in-memory repository applies the same checks under its
repository lock. Concurrent overlap or sequence races cannot both publish.

## Evidently boundary

`MonitoringEngine` is the stable engine interface. `EvidentlyMonitoringEngine`
targets Evidently 0.7's `DataDriftPreset`, `ClassificationPreset`, explicit binary
classification mapping, and JSON snapshot export. The adapter imports Evidently
and pandas only inside the isolated call; if that runtime is absent or fails, the
API returns a controlled `evidently_runtime_unavailable` or
`evidently_report_failed` code.

The control-plane dependency lock deliberately does not absorb Evidently's larger
runtime graph. End-to-end tests use a strict engine double and verify the same
artifact and repository boundary. The dedicated worker now has a 75-package,
1,630-hash Linux/AMD64 lock, digest-pinned non-root image, real-preset acceptance
fixture, static manifest validator, and live CI job. Linux execution plus its
local acceptance now passes in a network-disabled Docker container. Linux CI and
release execution, the SBOM/license decision, vulnerability result, immutable
registry digest, signature, and attestation remain release gates.

The real adapter fixture passed locally both in the temporary Windows CPython
3.13.15 environment and in the pinned Linux/AMD64 container. Both executions
produced the same aggregate snapshot hash. These are development checks, not
published image provenance.

## Guided workspace

`/monitoring` has a clearly marked preview and a live development connection. It
lists successful batches, accepts additional label CSVs until cumulative coverage
reaches 100%, identifies each increment by sequence, triggers cumulative report
creation, and shows aggregate performance deltas, label coverage, drift decisions,
top feature drift scores, and the engine version. Its same-origin route validates
opaque IDs and file size, forwards only development tenant/actor context, uses no
browser storage, and returns controlled errors.

## Next step

Run, scan, publish, sign, and attest the isolated Evidently image in Linux CI and
review its generated license evidence. Typed alert and governed proposal-only
retraining evidence is described in `MONITORING_ALERT_RETRAINING_SLICE.md`; the
review and bounded comparison workflow is implemented, while candidate
acceptance and the production identity/OPA boundary remain open.
