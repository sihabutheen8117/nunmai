# Governed binary-classification design slice

## Purpose

This slice turns immutable snapshot/profile evidence into a deterministic
`PipelinePlan` and a pending prediction-design approval. It does not train on an
unapproved design.

The request names the dataset version, target, positive class, entity key(s),
optional as-of column, business costs, metric, and per-column prediction-time
availability. This is the intended human boundary: Nunmai automates technical
planning but does not invent when a business field becomes available.

```text
POST /v1/projects/{project_id}/prediction-designs
Idempotency-Key: at-least-16-safe-characters
```

Prior proposals can be listed from:

```text
GET /v1/projects/{project_id}/prediction-designs
```

Each proposal has a live, derived review view and an append-only decision endpoint:

```text
GET  /v1/projects/{project_id}/prediction-designs/{plan_id}
POST /v1/projects/{project_id}/prediction-designs/{plan_id}/decisions
```

Decision requests contain `approve` or `reject`, the reviewer's roles, and a
rationale. Actor identity and decision time are taken from request context, never
from the body. An exact retry by the same actor returns the existing decision;
attempting to replace it returns a conflict.

## Deterministic decisions

The planner validates that:

- the dataset version resolves to the exact project snapshot/profile;
- the target exists, has no nulls, has exactly two observed values, and is
  compatible with the positive-class type;
- entity keys exist and contain no nulls;
- an as-of column, when supplied, is a date or datetime;
- at least 20 rows and one safe feature remain; and
- every ordinary feature has confirmed prediction-time availability.

It automatically excludes:

- target, entity, and as-of columns from model features;
- declared post-outcome or user-excluded columns;
- names with strong future/post-outcome leakage signals;
- constants, columns with at least 95% missing data, likely identifier strings,
  and unsupported logical types.

Accepted numeric fields are passed through or imputed with the median. Supported
categorical/boolean/time fields receive deterministic imputation and encoding
steps. The plan uses a fixed seed, a temporal split when an as-of column exists,
otherwise a stratified split, blocking quality expectations, a retained logistic
baseline, batch-first deployment, and proposal-only retraining.

## Approval and lineage

The response contains one decision for every profiled column, the complete plan,
and a frozen `prediction_design` approval request. The approval requires an
independent `ml_reviewer`; the requester cannot approve their own plan. Its
evidence fingerprints the dataset snapshot, aggregate profile, plan, and approval
request exactly.

The proposal and approval request are persisted together under forced tenant RLS.
`plan.validated` and chained `approval.requested` audit events are appended in the
same transaction. Replaying the exact request returns the same IDs and evidence.
Approval decisions are stored append-only with the exact request fingerprint and
an `approval.decided` audit event in one transaction. Approval status is never a
mutable database flag: it is freshly derived as pending, approved, rejected, or
expired from the frozen request and immutable decisions.

The execution authorization function returns a plan only when an independent,
matching approval is still approved at authorization time. It rejects pending,
rejected, expired, future-dated, stale, or fingerprint-mismatched evidence.

## Current limits

- Preparation and training endpoints are not implemented yet. The approved-only
  execution function is ready for the preparation worker to consume in the next
  slice.
- User identity and roles still come from local development headers/body fields.
  Production identity and roles must come from validated tokens and policy
  decisions; this mechanism is not a production authorization source.
- The profile deliberately stores no class values or frequencies, so the planner
  verifies binary cardinality and positive-class type but the preparation gate must
  confirm the requested positive value is actually present.
- Name-based leakage exclusion is a conservative first rule, not a replacement for
  semantic/time-aware and statistical leakage evaluation.
- Only binary classification is implemented by this planner version.
