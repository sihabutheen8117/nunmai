# Retraining Execution and Shared-Window Comparison Slice

Status: bounded retraining execution and immutable challenger comparison implemented

## Authority boundary

An approved retraining proposal still grants no execution authority. A distinct
human with the controlled `operations_approver` role must authorize one bounded
train-and-compare run. The operations authorizer cannot be the proposal requester
or any actor who decided the proposal approval.

The resulting `RetrainingExecutionAuthorization` permits only training and
comparison. Candidate acceptance, production promotion, traffic, and automatic
execution remain contract-enforced `false` values. One proposal can produce at
most one immutable comparison.

## Training and comparison evidence

Training replays the exact already-approved prepared train and validation
artifacts. The retained monitoring window is never used for training or model
selection. Challenger and incumbent are then evaluated on that same frozen,
labeled monitoring window.

`RetrainingCandidateComparisonManifest` retains both models' ROC AUC, PR AUC,
Brier score, log loss, accuracy, confusion counts, business cost, inference
latency, and the derived materiality, calibration, latency, and explanation
gates. Its terminal result is `comparison_passed` or `no_go`; neither result
accepts the challenger or changes a champion alias.

## API and persistence

- `POST /v1/projects/{project_id}/retraining-proposals/{proposal_id}/comparisons`
  authorizes and executes one comparison or exactly replays retained evidence.
- `GET /v1/projects/{project_id}/retraining-comparisons` lists tenant-scoped
  comparisons; the item route returns one immutable manifest.
- Migration `0016_retraining_candidate_comparisons.sql` adds exact proposal,
  report, plan, preparation, prediction, package, and model lineage; tenant
  idempotency; one-comparison-per-proposal uniqueness; and append-only forced RLS.
- Migration `0017_retraining_runtime_grants.sql` grants the non-owner application
  role only `SELECT` and `INSERT` on the schema-owned monitoring-alert and
  retraining-comparison tables. It grants no update or delete authority.
- `retraining.execution_authorized -> retraining.comparison_completed` extends
  the tamper-evident audit chain after the proposal's `approval.decided` event.

## Guided workspace

`/retraining-review` keeps ML review and operations authorization visibly
separate. After approval, a distinct operations actor can authorize the bounded
run. Completed evidence shows both metric sets, the derived gates, the
evaluation-only monitoring policy, and the still-false downstream authorities.
When every gate passes, the original operations authorizer can explicitly open
the separate retrained-candidate acceptance flow described in
`RETRAINED_CHALLENGER_ACCEPTANCE_SLICE.md`.

## Verification

The default suite covers actor separation, exact retry without retraining,
changed-key conflicts, the shared-window policy, no-go evidence, tenant hiding,
and audit chaining. A live acceptance test creates a fresh governed lifecycle
through PostgreSQL and SeaweedFS using the non-superuser application role,
persists the comparison, verifies forced RLS and the JSONB authorization column,
and confirms cross-tenant concealment. Migration 0016 and the corrective
least-privilege grant migration 0017 both apply and replay idempotently.

The optimized web build and TypeScript checks pass. In-app visual and
accessibility inspection remains unperformed because no connected browser was
available in the verification session.

## Next step

The separate candidate nomination and acceptance decision are implemented in
`RETRAINED_CHALLENGER_ACCEPTANCE_SLICE.md`. The next bounded step is packaging an
accepted retrained model without changing the champion alias. Production
promotion, traffic, and rollback remain later explicit policy transitions.
Production identity/OPA enforcement and registry-grade worker provenance remain
open gates.
