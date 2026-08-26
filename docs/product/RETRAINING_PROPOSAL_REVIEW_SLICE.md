# Retraining Proposal Review Slice

Status: dedicated reviewer decision and frozen candidate-comparison requirements implemented

## Boundary

One `RetrainingProposalReview` is freshly derived from an immutable monitoring
alert evaluation, its exact monitoring report and approved plan, and the
append-only decisions for the proposal approval request. Review state is not a
mutable status field. Pending, comparison-requested, rejected, and expired
dispositions are derived from the approval request, its decisions, and the
evaluation time.

The proposal requester cannot decide their own request. A decision requires the
controlled `ml_reviewer` role, a substantive rationale, and the exact retained
approval-request fingerprint. Exact retries return the same derived review;
changed decisions by the same reviewer conflict.

## Frozen comparison requirements

Every review includes `RetrainingCandidateComparisonRequirements`. This evidence
binds the proposal, approved plan and objective, retained monitoring window,
incumbent deployment and model version, primary and required metrics,
materiality threshold, label count and coverage floor, latency ceiling, and the
required evaluation gates.

An approval changes the derived disposition to
`candidate_comparison_requested`. It does not start training or run a challenger
comparison. The contracts enforce `false` for training, candidate acceptance,
production promotion, traffic, and automatic-execution authority. Any future
challenger must be evaluated against the incumbent on this same frozen window
and still pass separate candidate-acceptance and production-promotion gates.

## API and persistence

- `GET /v1/projects/{project_id}/retraining-proposals` lists tenant-scoped
  derived reviews.
- `GET /v1/projects/{project_id}/retraining-proposals/{proposal_id}` returns one
  derived review and hides cross-tenant evidence.
- `POST /v1/projects/{project_id}/retraining-proposals/{proposal_id}/decisions`
  records an immutable reviewer decision and returns the newly derived review.
- Migration `0015_retraining_proposal_review.sql` makes proposal lookup unique
  within an organization while retaining the existing forced-RLS, append-only
  evidence model.
- The generic `approval.decided` audit event references the proposal approval
  request and chains to its `approval.requested` event. No execution lifecycle
  event is emitted because no execution was authorized or started.

## Guided workspace

`/retraining-review` loads retained proposals, shows their typed alert triggers,
frozen comparison requirements, and five false authority flags, and supports a
rationale-gated ML-reviewer decision. Preview evidence remains available when a
local project is not connected.

## Verification

The API test covers requester self-review denial, pending derivation, approval,
exact replay, changed-decision conflict, list and cross-tenant behavior, frozen
comparison lineage, authority separation, and audit chaining. Migration tests
cover the proposal uniqueness constraint alongside append-only forced RLS.

## Downstream implementation

The separate operations authorization, bounded training run, and shared-window
challenger comparison are now implemented in
`RETRAINING_EXECUTION_COMPARISON_SLICE.md`. Passing challengers can now be
explicitly nominated and independently accepted or rejected through
`RETRAINED_CHALLENGER_ACCEPTANCE_SLICE.md`. Packaging, production promotion, and
traffic remain separate explicit authorities. Production identity/OPA
enforcement and registry-grade worker provenance remain open gates.
