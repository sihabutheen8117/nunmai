# ADR-006: Approvals, audit events, and model-promotion policy

Status: Accepted for Phase 0  
Date: 2026-08-24

## Context

Nunmai changes data use, prediction design, candidate acceptance, and production
behavior. A boolean `approved` flag cannot prove who reviewed which immutable
evidence under which policy. Likewise, treating `champion` as a mutable model
state makes rollback and concurrent promotion unsafe.

## Decision

Approval requests are immutable, tenant-scoped records containing a typed subject,
immutable evidence references, an expiry, and a frozen policy snapshot. Decisions
are append-only and cite the exact request fingerprint. Qualified distinct human
actors satisfy role/count requirements; self-approval is disabled unless the
frozen policy explicitly permits it. Any qualified rejection rejects the request.
Expired approvals cannot be reused.

Mandatory human approval applies to data use, prediction design, candidate
acceptance, production promotion, and retraining promotion. Initial role names are
policy vocabulary, not authorization by themselves; production actor roles come
from validated identity claims and OPA decisions.

Model-version lifecycle state is separate from mutable aliases. Registered models
may be nominated, then accepted or rejected, and eventually archived. `champion`
is a compare-and-swap alias pointing to an accepted immutable model version.
Promotion and rollback both require an approved production-promotion request,
passed evaluation/signature/smoke-test gates, and a retained rollback pointer.
Emergency rollback policy may be introduced only through a later ADR.

All privileged and lifecycle-changing attempts emit a versioned audit event,
including denied and failed attempts. Audit actions use a controlled taxonomy;
events contain no free-form metadata or secrets. Each event records actor, tenant,
resource, outcome, correlation, optional policy/reason codes, a previous-event
pointer, and a SHA-256 fingerprint of its semantic payload. Audit decisions and
promotion events are append-only at the database-policy layer.

Idempotency keys are unique within a tenant. Promotion updates use the expected
current champion so a concurrent or stale command fails rather than overwriting a
newer decision.

## Consequences

- Approval evidence is reproducible and policy changes do not reinterpret history.
- Separation of model state and aliases supports safe rollback and multiple
  environment aliases without mutating model artifacts.
- Policy evaluation and state transitions are deterministic contract functions.
- New approval kinds, audit actions, roles, or weakened gates require schema and
  policy review.
- Cryptographic event signing and external immutable audit export remain later
  hardening; payload hashes and append-only policies are the Phase 0 baseline.
