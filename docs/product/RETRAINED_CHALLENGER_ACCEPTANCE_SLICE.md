# Retrained Challenger Candidate Acceptance Slice

Status: explicit nomination and independent terminal acceptance implemented

## Boundary

A retrained challenger can enter candidate review only when its exact immutable
shared-window comparison has `comparison_passed`. A `no_go` comparison cannot
create a model version or approval request.

The operations actor who authorized the bounded comparison must explicitly
nominate its challenger. Nomination registers a new immutable model version in
`candidate` state and opens a 14-day `candidate_acceptance` request requiring one
`ml_reviewer`. The operations requester cannot decide that request.

Acceptance changes only `candidate -> accepted`; rejection changes only
`candidate -> rejected`. Both are terminal, evidence-linked transitions.
Packaging, production promotion, champion replacement, traffic, and automatic
execution remain contract-enforced `false` and are not performed by this slice.

## Evidence and APIs

`RetrainedChallengerCandidate` embeds the exact passing comparison and its
fingerprint, challenger model artifact, deterministic candidate/model/approval
identifiers, frozen approval policy, operations rationale, and false downstream
authorities. `RetrainedCandidateAcceptanceTransition` retains the exact candidate,
comparison, approval, triggering decision, and derived terminal evaluation.

- `POST /v1/projects/{project_id}/retraining-comparisons/{comparison_id}/candidate`
  nominates or exactly replays the passing challenger.
- `GET /v1/projects/{project_id}/retraining-comparisons/{comparison_id}/candidate/acceptance`
  freshly derives the pending or terminal review.
- `POST /v1/projects/{project_id}/retraining-comparisons/{comparison_id}/candidate/acceptance/decisions`
  appends one qualified reviewer decision and atomically applies a terminal state.

The audit chain extends
`retraining.comparison_completed -> model.registered -> model.nominated ->
approval.requested -> approval.decided -> model.accepted|model.rejected`.

## Persistence and isolation

Migration `0018_retrained_candidate_acceptance.sql` adds append-only
`retrained_challenger_candidates` and
`retrained_candidate_acceptance_transitions` tables. Both have exact foreign-key
lineage, one-candidate-per-comparison/model/approval constraints, tenant
idempotency, forced RLS, select/insert-only policies, and only `SELECT, INSERT`
runtime grants for `nunmai_app`. The existing `model_versions` row is the sole
mutable lifecycle record and is updated under a guarded candidate-state lock.

## Guided workspace

`/retraining-review` shows nomination only for a passing comparison and only to
its original operations authorizer. Once nominated, it shows the separate ML
review, immutable decisions, authoritative model state, and still-false
packaging/promotion/traffic authorities.

## Verification

Domain tests cover passing-only nomination, operations authority, exact evidence,
independent approval, expiry without state mutation, rejection, and terminal lineage. API tests cover exact retries,
self-decision denial, acceptance, tenant hiding, and the full audit chain.
Migration tests enforce append-only RLS and least-privilege grants. The live
PostgreSQL/SeaweedFS test deliberately degrades the incumbent, produces a passing
challenger on the shared window, nominates and accepts it through the
non-superuser application role, and verifies forced RLS on both new tables.

Four standalone retrained-candidate JSON Schemas, OpenAPI, and TypeScript
declarations regenerate byte-stably. The complete default suite collects 201
tests: 198 pass and three opt-in integrations skip; the focused 28 checks and the
live retraining acceptance path pass separately. Python compilation, policy and
worker integrity gates, TypeScript checks, the optimized web build, and an HTTP
200 `/retraining-review` smoke check also pass. Visual, click-level, responsive,
and accessibility inspection remains pending because no browser surface is
connected.

## Next step

Add an accepted-retrained-model packaging boundary before any production
promotion work. Packaging must clone and validate the exact retained challenger
artifact and must not change the champion alias or route traffic. Production
identity/OPA enforcement and registry-grade provenance remain open gates.
