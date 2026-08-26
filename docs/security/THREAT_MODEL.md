# Nunmai Phase 0 Threat Model

Status: Active baseline  
Date: 2026-08-24  
Scope: MVP control plane, data execution, model serving, and supporting platform services

## Security objective

Nunmai is designed to automate data engineering and predictive ML with minimal
human effort. Automation must fail closed when tenant identity, data meaning,
classification, authorization, artifact lineage, or deployment evidence is
missing or contradictory. The engine may automate technical execution; it may
not silently invent business meaning, weaken isolation, or bypass approval.

## Protected assets

- customer source data, immutable snapshots, prepared data, and features;
- credentials, identity tokens, signing keys, and workload identities;
- prediction objectives, labels, predictions, and delayed outcomes;
- pipeline plans, code/image identity, experiment evidence, and model artifacts;
- approval decisions, audit events, model aliases, and rollback pointers;
- tenant metadata, billing/usage metadata, telemetry, backups, and restore evidence.

## Trust boundaries

```text
User/browser
    | OIDC identity + tenant policy
    v
Web/API control boundary ----> PostgreSQL metadata boundary
    | approved immutable plan       | forced RLS
    v                               v
Orchestrator/workload boundary -> Tenant object-storage boundary
    | isolated job identity          | tenant-scoped immutable paths
    v
Model registry/build boundary -> Serving boundary -> Prediction consumer
    | approved model + signature      | revision identity + logging
    v
Explicit egress boundary (customer sources / notifications / optional providers)
```

Local development headers and environment secrets are outside the production
trust model. Staging and production must use the controls declared by ADR-007.

## Threats and required controls

| Threat | Failure mode | Preventive or detective controls | Required verification |
| --- | --- | --- | --- |
| Tenant spoofing | A caller selects another organization | Token-derived tenant, OPA decision, transaction-local tenant context, forced RLS | Cross-tenant API/database/object/workload tests |
| Object-path escape | A connector writes outside its tenant/project/version prefix | Opaque IDs, canonical paths, adapter conformance guard, no caller-selected destination | Traversal and wrong-prefix contract tests |
| Credential disclosure | Secrets enter contracts, logs, artifacts, prompts, or model features | Credential references only, OpenBao in cluster, redaction, restricted classification, feature prohibition | Secret-field scans and handling-policy tests |
| Unsafe generated execution | An LLM or user supplies arbitrary code/SQL | Typed operator allowlist, structured table locators, isolated workers, no production credentials | Invalid-plan/operator/SQL tests |
| Prompt injection or metadata exfiltration | Data values influence an external LLM or confidential fields leave Nunmai | Deterministic planner, explicit egress, schema-only sanitized payloads, confidential/restricted third-party denial | Egress topology and data-handling tests |
| Training-data poisoning | Malicious or corrupt records silently change a model | Immutable snapshots, checksums, quality gates, profile evidence, baseline comparison, approval | Poison/quality benchmark fixtures |
| Target leakage | Future or post-outcome fields create false performance | Prediction-time semantics, leakage rules, time/group-aware splits, promotion blocker | Known leakage-trap benchmark |
| Artifact substitution | A different dataset, plan, image, or model is deployed | Checksums, immutable manifests, digest-pinned/signed images, exact evidence references | Manifest and signature/promotion tests |
| Approval spoofing or replay | An old or unrelated approval authorizes a release | Frozen request fingerprint, expiry, qualified distinct actors, subject binding, compare-and-swap promotion | Governance contract and replay tests |
| Audit tampering | Evidence is altered or deleted | Typed append-only events, semantic hash, previous-event link, restricted database policies | Hash/revision and append-only RLS tests |
| Model theft or extraction | Public inference reveals model behavior/artifacts | No public registry/storage, authenticated serving, quotas/rate limits, response minimization | Exposure validation and later abuse/load tests |
| Membership or attribute inference | Predictions reveal sensitive training information | Restricted-data approval, feature controls, output minimization, segment/privacy review | Later privacy and model-card checks |
| Denial of service / cost exhaustion | Oversized inputs or training requests consume resources | Payload limits, quotas, compute budgets, isolation, timeouts, concurrency limits | Benchmark and load tests |
| Supply-chain compromise | Malicious dependency or image reaches runtime | Locks, SBOM, license/security scans, digest pinning, signatures | CI supply-chain gates and admission tests |
| Monitoring leakage | Row values or PII enter logs, metrics, or MLflow | Aggregate/schema-only telemetry, redaction, data-handling policy | Telemetry/model-tracking denial tests |
| Backup/residency violation | Data is copied to an unapproved region or cannot be restored | Region/residency policy, encryption, retention, backup/restore evidence | Release topology gate and restore exercise |

## Autonomous-engine abuse cases

The following decisions must never be inferred silently:

- the business target, positive class, prediction cutoff, horizon, or label delay
  when more than one plausible interpretation remains;
- permission to use restricted data for training, inference, export, or support;
- treating direct identifiers, credentials, authentication data, or biometrics as
  model features;
- sending confidential/restricted values or free text to an external LLM;
- production promotion without required approval, evidence, signature, smoke test,
  and rollback pointer;
- retry behavior that mutates an already published immutable version.

Ambiguous classification, low detector confidence, contradictory time semantics,
and unsupported transformations create a review/block result rather than an
automatic guess.

## Security invariants

1. Tenant identity is derived from validated identity, never a production request body.
2. Every tenant-table transaction and workload carries a single tenant context.
3. Every data movement is evaluated against classification, purpose, destination,
   payload form, controls, and current authorization.
4. Unclassified requested fields fail closed.
5. Credentials/authentication values cannot become model inputs.
6. Telemetry and model tracking receive no row-level customer values.
7. External LLM use is optional, explicit, and limited to sanitized non-confidential
   schema metadata; production egress is currently disabled entirely.
8. Published datasets, plans, models, and evidence are immutable.
9. Production promotion is a policy decision over exact evidence, not an engine side effect.
10. Denied and failed actions remain auditable without recording sensitive values.

## Residual risks and incomplete evidence

- The first design-partner data, legal basis, retention policy, and jurisdiction are unknown.
- Automated detectors will have false positives and false negatives; benchmark
  thresholds and a review UX are not implemented yet.
- Privacy attacks, poisoning, leakage, drift, and cost-abuse fixtures remain to be built.
- Local Docker/PostgreSQL forced-RLS and signed SeaweedFS immutability controls
  have runtime evidence; staging/production network, identity, and storage controls
  remain unverified.
- OPA policies, Kubernetes resources, secret integration, signed images, SBOM,
  rate limiting, backup/restore, and incident runbooks are not implemented.
- External LLM production use has no approved policy and remains blocked.

This threat model must be reviewed when a new source, prediction task, generated
operation, external provider, deployment model, regulated data category, or public
serving mode is introduced, and at every phase exit.
