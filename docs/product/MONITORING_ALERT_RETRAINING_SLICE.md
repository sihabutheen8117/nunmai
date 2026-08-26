# Monitoring Alert and Retraining-Proposal Slice

Status: deterministic typed alerts, proposal-only evidence, and dedicated review implemented

## Boundary

One immutable `MonitoringAlertEvaluationManifest` evaluates one retained
monitoring report against the exact approved `PipelinePlan`. Threshold names are
controlled by the contract and the evaluated values are retained with the report
and plan fingerprints. Supported signals are dataset drift share, prediction
positive-rate delta, ROC AUC drop, PR AUC drop, Brier score increase, log-loss
increase, and accuracy drop.

The evaluation contains aggregates and fingerprints only. It never contains raw
rows, prediction IDs, probabilities, or labels.

## Proposal-only response

Any threshold breach creates one immutable `RetrainingProposal` with a pending
`retraining_proposal` approval request for an ML reviewer. The requester cannot
approve their own proposal. A proposal is review evidence, not an execution
command: `training_authorized`, `promotion_authorized`, `traffic_authorized`, and
`automatic_execution` are contract-enforced `false` values.

No-alert evaluations contain no proposal. The `pre_authorized` retraining policy
fails closed in this slice.

## API and persistence

- `POST /v1/projects/{project_id}/monitoring-reports/{monitoring_report_id}/alert-evaluations`
  creates or exactly replays one evaluation.
- `GET /v1/projects/{project_id}/monitoring-alert-evaluations` and its item route
  expose tenant-scoped immutable evidence.
- Migration `0014_monitoring_alerts_retraining.sql` adds the append-only,
  forced-RLS evaluation table, the dedicated approval kind, and typed audit
  actions.
- `monitoring.alerts_evaluated`, `retraining.proposal_created`, and
  `approval.requested` form an evidence-fingerprinted chain from the retained
  monitoring report. PostgreSQL publishes the evaluation, optional approval
  request, and all audit events in one transaction.
- One evaluation is allowed per monitoring report. Exact idempotent retries
  return the retained object; changed or second-key evidence conflicts.

## Guided workspace

`/monitoring` can evaluate any retained report, show typed threshold breaches,
and display the pending proposal and its four false authority flags. The
same-origin route validates report IDs and immutable request keys before
forwarding to the control plane.

The separate `/retraining-review` workspace derives the proposal disposition
from append-only approval evidence and shows frozen shared-window candidate-
comparison requirements. Approval requests comparison evidence only; it cannot
start training, accept a candidate, promote a model, or route traffic. See
`docs/product/RETRAINING_PROPOSAL_REVIEW_SLICE.md`.

## Verification

The API test follows a complete prediction, delayed-label, Evidently-report,
alert, proposal, and audit-chain path. It verifies exact retry, one-report
uniqueness, cross-tenant hiding, pending review, and the absence of execution
authority. Migration tests cover append-only forced RLS and lineage constraints.

## Downstream implementation

Dedicated proposal review and the separately authorized shared-window
challenger comparison are now implemented in
`RETRAINING_PROPOSAL_REVIEW_SLICE.md` and
`RETRAINING_EXECUTION_COMPARISON_SLICE.md`. Passing challengers now enter the
separate nomination and acceptance boundary in
`RETRAINED_CHALLENGER_ACCEPTANCE_SLICE.md`. Production packaging, promotion, and
traffic remain separate. Production identity/OPA enforcement and registry-grade
worker provenance remain open gates.
