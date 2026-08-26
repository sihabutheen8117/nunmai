# Kubernetes and Helm

Production-oriented Helm charts begin in the deploy-and-operate phase. Phase 0
keeps the local topology lightweight while preserving the ADR-007 boundaries.

Charts will be grouped into control, execution, and serving releases. They must
implement the checked-in environment contract rather than weakening it:

- separate service accounts and least-privilege RBAC for API, worker, serving,
  orchestration, identity, policy, and telemetry workloads;
- default-deny ingress and egress with only declared topology flows;
- Keycloak/OIDC identity, OPA decisions, and OpenBao-backed secret references;
- digest-pinned images in staging and signed/attested images for production;
- no public ingress for PostgreSQL, object storage, orchestration, MLflow,
  identity administration, policy, secrets, or telemetry;
- tenant context and forced PostgreSQL RLS across API and worker transactions.

The production reference manifest is not release eligible and is not a substitute
for charts, restore evidence, supply-chain identities, or environment acceptance
tests.
