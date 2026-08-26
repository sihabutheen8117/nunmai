# Candidate Acceptance Slice

Status: implemented development vertical slice

## Purpose

This slice turns a nominated model's immutable `candidate_acceptance` request
into an independently reviewed terminal model state. It does not change the
candidate experiment manifest or model artifacts. Instead, it retains a separate
append-only transition record and updates the authoritative model-version state
atomically.

## API

- `GET /v1/projects/{project_id}/candidate-experiments/{experiment_id}/acceptance`
  returns the candidate, append-only decisions, freshly derived evaluation,
  authoritative model state, and optional terminal transition.
- `POST /v1/projects/{project_id}/candidate-experiments/{experiment_id}/acceptance/decisions`
  records one immutable human decision and, when the frozen policy reaches a
  terminal outcome, transitions the model to `accepted` or `rejected`.

The current frozen candidate policy requires one independent `ml_reviewer`.
Identity and decision time come from request context. The development API still
accepts role claims in the request body; production must derive reviewer roles
from validated identity and policy decisions.

## State and evidence rules

- Only an experiment whose retained recommendation is `nominate` and whose
  manifest contains an exact candidate-acceptance request can enter review.
- Decisions cite the exact approval-request fingerprint and are immutable per
  approval and actor. Exact retries reuse the same decision; replacement attempts
  conflict.
- Self-review, service actors, unqualified roles, expired decisions, cross-tenant
  reads, and decisions after a terminal transition fail closed.
- Approval changes `candidate -> accepted`; a qualified rejection changes
  `candidate -> rejected`. Expiry alone leaves the model in `candidate` with an
  expired review, so no accepted status can be inferred from stale evidence.
- A typed transition binds the candidate-manifest fingerprint, approval-request
  fingerprint, terminal approval evaluation, triggering decision, actor, time,
  correlation ID, and exact from/to states.
- The candidate manifest remains immutable and continues to describe the state at
  nomination. Current lifecycle state comes from the authoritative model-version
  record plus its append-only transition evidence.

## Transaction and audit

Migration `0008_candidate_acceptance.sql` adds append-only, forced-RLS transition
evidence linked to the candidate experiment, model version, approval request, and
triggering approval decision. Every decision transaction locks the candidate
model row and requires its current state to remain `candidate`.

The repository transaction writes the approval decision and `approval.decided`
event. For a terminal outcome it also updates the model state, inserts the typed
transition, and writes `model.accepted` or `model.rejected`. The lifecycle event
points to the decision event, preserving the audit chain. A concurrency loss
rolls the entire transaction back.

## Boundaries

Acceptance is permission to begin packaging validation; it is not production
promotion. The next slice now builds an immutable BentoML/OCI package only after
checking this exact accepted transition and proving preprocessing, signature, and
prediction parity. The resulting `package_validated` record still authorizes no
traffic. Deployment revisions, production-promotion approval, champion alias
changes, prediction APIs, and rollback remain later slices. See
`BENTOML_PACKAGE_SLICE.md`. An accepted AutoGluon candidate is also not yet
production-ready until the separate workers' Linux acceptance, SBOM/license,
vulnerability, and signed-provenance gates pass.

## Reviewer experience

The Next.js `/model-review` workspace now presents retained baseline/candidate
comparisons, model-card evidence, leaderboard context, feature importance,
resource adherence, immutable lineage, and current acceptance state. In live
development mode it records approve/reject decisions through a same-origin server
route while the control plane remains authoritative for every policy and state
transition. See `MODEL_REVIEW_UI_SLICE.md`.
