# ADR-007: Local, staging, and production topology

Status: Accepted for Phase 0  
Date: 2026-08-24

## Context

Nunmai needs a low-friction developer environment without allowing local shortcuts
to become production defaults. Staging must exercise the security and deployment
shape used in production, while the first-beta hosting model, region, residency,
and operational ownership are still product decisions.

## Decision

Local development uses host-run web/API processes plus Docker Compose dependencies
on one workstation. Only explicitly needed ports bind to host loopback. PostgreSQL is the first active dependency; object
storage, Dagster, MLflow, worker, and serving profiles activate as their vertical
slices arrive. Local identity headers and environment-provided development secrets
are allowed only in this topology, and local is never release eligible.

Staging and production use Kubernetes with three logical workload boundaries:

1. control: web, API, metadata, identity, authorization, and audit;
2. execution: Dagster control plus isolated tenant-scoped worker jobs;
3. serving: independently scalable BentoML revisions and inference telemetry.

Platform data services are cluster-internal or managed external services. Only
web, API, and approved model-serving ingress may be public. Cluster environments
require TLS, Keycloak/OIDC identity, OPA authorization, OpenBao-backed secret
references, workload identities, forced PostgreSQL RLS, default-deny network
policies, explicit egress, and digest-pinned images. Production release additionally
requires signed images, encryption, backups, restore evidence, concrete region and
residency policy, redundant core workloads, and no unresolved topology decisions.

The `EnvironmentTopology` Pydantic/JSON Schema contract is the authoritative
machine-readable topology policy. Versioned local, staging, and production
manifests declare every standard service boundary, exposure, image identity,
replica count, network flow, egress rule, data-protection control, and release
gate. CI validates all manifests.

The checked-in production manifest is a secure hosted-Kubernetes reference, not a
beta deployment commitment. It remains `release_eligible: false` until the hosting
model, region/residency, workstream owners, approver roles, restore evidence, and
real signed image digests are approved. Customer-managed packaging requires a
variant manifest and installation/upgrade/backup responsibilities before release.

## Consequences

- Development remains lightweight while insecure defaults fail schema validation
  outside local.
- Staging is the first environment allowed to claim deployment/security parity;
  local success alone cannot satisfy a release gate.
- Network flows and external egress become reviewable contract changes.
- Kubernetes/Helm implementation can proceed incrementally without inventing a
  different trust model.
- Reference image digests and service accounts are placeholders until build and
  supply-chain workflows produce real identities; this keeps production blocked.
