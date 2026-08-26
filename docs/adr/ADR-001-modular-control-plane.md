# ADR-001: Modular control plane with isolated workers and serving

Status: Accepted for Phase 0  
Date: 2026-08-24

## Context

The product architecture defines multiple logical services. Deploying each boundary independently during the MVP would increase infrastructure, transaction, local-development, and end-to-end testing costs before the golden path is proven.

## Decision

Implement the control plane as one FastAPI deployable with explicit project, connector, profile, planner, quality, training, registry, deployment, monitoring, policy, and audit modules.

Long-running data and ML work executes in isolated Dagster worker containers. Approved models are packaged and deployed separately through BentoML. The Next.js application calls only Nunmai APIs.

Logical modules must communicate through domain interfaces and normalized contracts. External-engine identifiers must not appear in public API contracts.

## Consequences

- Local development and transaction management remain tractable.
- Worker and serving workloads can scale independently.
- A module may later be extracted into a service when scale, fault isolation, security, or team ownership provides evidence for the split.
- Module-boundary tests are required to prevent a hidden monolith.

