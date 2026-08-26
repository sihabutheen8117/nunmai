# Approved deterministic preparation slice

## Purpose

This slice turns an immutable snapshot and independently approved prediction
design into checksummed train, validation, and test Parquet artifacts. It does
not train a model. Preparation always reloads the proposal, all append-only
decisions, and the exact snapshot/profile evidence before executing.

```text
POST /v1/projects/{project_id}/prediction-designs/{plan_id}/preparations
Idempotency-Key: at-least-16-safe-characters

GET /v1/projects/{project_id}/preparations
```

The POST fails unless the frozen prediction-design request is approved,
unexpired, independent of the requester, and still fingerprints the exact plan.
Historical manifests remain readable after approval expiry, but a POST retry
still passes the current authorization gate before reusing artifacts.

## Execution behavior

The local execution path:

1. verifies the snapshot manifest/profile/plan/approval lineage;
2. reads every selected Parquet artifact and verifies its size and SHA-256;
3. executes the approved blocking target/entity quality expectations;
4. confirms that the exact positive class is present;
5. creates either a deterministic stratified split or a group-aware chronological
   split with the approved time embargo;
6. fits imputation values and category vocabularies on the training partition
   only;
7. applies numeric, ordinal, and one-hot transformations to all partitions;
8. publishes transformer and partition artifacts first and the manifest last;
9. stores the manifest with a `preparation.completed` audit event atomically.

Every partition must contain both target classes. Unsupported operators, quality
rules, feature types, split strategies, non-finite values, excessive categorical
cardinality, missing evidence, and fingerprint mismatches block publication.
Prepared feature names are opaque ordinals. Category values and learned
imputation values exist only in the tenant-scoped transformer artifact; they are
not returned in the manifest or audit payload.

## Reproducibility and lineage

The manifest binds the preparation run to the organization, project, dataset,
profile, plan, approval request, and every qualifying decision fingerprint. It
records input/output/excluded row counts, class counts per partition, quality
results, feature lineage, transformer and partition checksums, runtime digest,
authorization time, and creation identity.

An exact retry verifies and reuses the immutable artifacts. Reusing a project
idempotency key for another plan conflicts. The PostgreSQL record is append-only,
foreign-keyed to its snapshot, plan, and approval, and protected by forced tenant
RLS.

## Current limits

- Execution is synchronous and uses the local artifact-store adapter; Dagster and
  remote S3 publication are not wired yet.
- Only the planner's binary-classification numeric, boolean, string, date, and
  datetime operators plus stratified/time splits are supported.
- The transformer artifact contains learned source-domain values and must be
  protected like prepared training data.
- Great Expectations is not embedded; this slice executes the approved typed
  quality rules directly and fails on unsupported rules.
- The retained logistic baseline is implemented; MLflow logging and budgeted
  AutoGluon candidate training are the next ML increment. See
  `docs/product/BASELINE_SLICE.md`.
