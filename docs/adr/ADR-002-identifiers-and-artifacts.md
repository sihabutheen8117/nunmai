# ADR-002: Opaque identifiers and immutable artifact manifests

Status: Accepted for Phase 0  
Date: 2026-08-24

## Context

Reproducibility and prediction lineage require stable identities for tenant, data, plan, run, model, deployment, and monitoring evidence. Names and paths cannot be used as identities because they are mutable and may disclose customer information.

## Decision

Use prefixed opaque UUID identifiers, such as `prj_<uuid>` and `run_<uuid>`. Every persisted record carries tenant scope, creation time, creator identity, and schema version.

Heavy artifacts use tenant-scoped, immutable paths. Each published artifact directory contains a manifest with checksums, input references, producing run, plan version, code image digest, parameters, and timestamps. Existing version paths are never overwritten.

Mutable concepts such as `champion` are aliases that point to immutable versions and emit an audit event when changed.

## Consequences

- Reproduction and rollback can resolve exact evidence.
- Human-readable names remain metadata and may change safely.
- Garbage collection and retention operate from explicit references rather than path guessing.
- Manifest schema compatibility becomes a release requirement.

