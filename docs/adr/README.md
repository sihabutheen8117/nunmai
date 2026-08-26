# Architecture Decision Records

ADRs capture durable technical decisions, their context, consequences, and replacement history.

Statuses:

- Proposed: under review and not yet binding.
- Accepted: current implementation baseline.
- Superseded: replaced by another ADR, with a link to the replacement.
- Rejected: considered but not selected.

Initial sequence:

1. Modular control plane and deployable units.
2. Immutable identifiers and artifact manifests.
3. Versioned `PipelinePlan` contract.
4. Tenant propagation and PostgreSQL RLS (`ADR-004-tenant-context-and-rls.md`).
5. Adapter interfaces and external-engine isolation (`ADR-005-adapter-boundaries.md`).
6. Approval, audit, and model-promotion policy (`ADR-006-approvals-audit-and-promotion.md`).
7. Local, staging, and production topology (`ADR-007-environment-topology.md`).
