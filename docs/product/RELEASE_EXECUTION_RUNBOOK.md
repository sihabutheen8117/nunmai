# Worker and BentoML Packager Release Execution Runbook

Status: authoritative GitHub source published; first CI remediation in progress;
release dispatch blocked by CI, legal/security review, and named-owner gates

## Scope and authority

This runbook covers four non-production release-evidence workflows:

| Component | Workflow | Evidence artifact |
| --- | --- | --- |
| AutoGluon worker | `autogluon-worker-release.yml` | `autogluon-worker-release-evidence` |
| Batch-scoring worker | `batch-scoring-worker-release.yml` | `batch-scoring-worker-release-evidence` |
| Evidently worker | `evidently-worker-release.yml` | `evidently-worker-release-evidence` |
| BentoML packager acceptance | `bentoml-packager-release.yml` | `bentoml-packager-release-evidence` |

A successful workflow produces candidate evidence. It does not authorize a
production deployment, model promotion, champion change, traffic, or a change to
any runtime manifest's `release_gate.eligible` field. A named accountable release
owner must review the exact digest-specific evidence and record a terminal
approval or rejection separately.

## Required external prerequisites

Do not dispatch until all of these are true:

1. The complete reviewed source is committed to the authoritative GitHub
   repository and the four workflow files exist on its default branch.
2. The operator has repository write access and authenticated GitHub CLI, web, or
   REST access; package publication is permitted for the repository owner.
3. The repository/organization plan and settings support GitHub artifact
   attestations. Private/internal repositories require the applicable GitHub
   Enterprise Cloud capability.
4. One named release owner and the required security/license reviewers are
   assigned. Shared or anonymous approval is not sufficient.
5. Pending legal/license decisions are either closed or represented by an
   explicit, owner-approved exception bound to the candidate digest.
6. The selected source revision has passed the full repository regression and has
   no unreviewed source changes.

The authoritative public repository is `sihabutheen8117/nunmai`, its default
branch is `main`, and authenticated Git SSH plus REST access are available. The
GitHub CLI and a connected browser are absent. A named release owner is not yet
recorded, the global license report remains `release_ready=false`, and the first
authoritative CI run failed, so dispatch remains prohibited.

## Local preflight

Run before publishing the source revision and again on that exact revision:

```powershell
.\.venv\Scripts\python.exe scripts\validate_autogluon_worker.py
.\.venv\Scripts\python.exe scripts\validate_batch_scoring_worker.py
.\.venv\Scripts\python.exe scripts\validate_evidently_worker.py
.\.venv\Scripts\python.exe scripts\validate_bentoml_packager_release.py
.\.venv\Scripts\python.exe scripts\generate_supply_chain.py --check
.\.venv\Scripts\python.exe -m pytest tests\worker
```

The release workflows grant only the GitHub permissions needed to read source,
publish packages, mint OIDC identities, create attestations, and create artifact
metadata. Every third-party action is pinned to a full commit SHA. Each worker
manifest must remain `eligible: false` during execution and review.

## Dispatch

Manual dispatch is preferred for the first evidence run so the operator can
select the reviewed default-branch revision and avoid accidental duplicate tag
runs. Replace `OWNER/REPOSITORY` and `main` with the authoritative values:

```powershell
gh workflow run autogluon-worker-release.yml --repo OWNER/REPOSITORY --ref main
gh workflow run batch-scoring-worker-release.yml --repo OWNER/REPOSITORY --ref main
gh workflow run evidently-worker-release.yml --repo OWNER/REPOSITORY --ref main
gh workflow run bentoml-packager-release.yml --repo OWNER/REPOSITORY --ref main
```

Record each run URL and immutable `headSha` immediately. Watch every run to a
terminal conclusion; do not treat a queued or partially successful run as
evidence. Tag-triggered runs remain available through the component-specific
`*-v*` patterns after tag ownership and immutability rules are approved.

## Evidence review

For each run, the release owner must download the named evidence artifact and
verify all of the following against the same `headSha` and published image digest:

- the workflow and every required step completed successfully;
- the image identity file names one GHCR image at an immutable `sha256:` digest;
- network-disabled, CPU/memory-bounded acceptance completed with its expected
  engine, row counts, parity tolerances, and no production authority;
- the CycloneDX SBOM matches the component's hash-locked dependency boundary;
- all licenses have an explicit approved decision or a bounded named exception;
- the machine-readable vulnerability report is retained and the enforced
  HIGH/CRITICAL policy passed without an unreviewed bypass;
- the Cosign verification JSON binds the digest to the exact repository workflow
  identity and GitHub Actions OIDC issuer;
- the registry attestation verifies for the exact digest and source repository;
- no raw probe rows, tenant data, credentials, tokens, or Docker socket exposure
  appear in retained evidence.

For the BentoML packager, also verify both build and published-image runtime
JSONL, exact `/v1/predict` parity, and absence of the ephemeral probe file. For
Evidently, verify the image identity and signature JSON added by the release
preflight hardening.

## Owner decision record

The governed decision must identify at least:

```text
component
source commit SHA
workflow run URL and run attempt
published image name and digest
SBOM and vulnerability-evidence hashes
Cosign certificate workflow identity and issuer
attestation verification result
license/security decisions and bounded exceptions
open risks
decision: approved or rejected
release-owner name and approval timestamp
```

Until the project selects an authoritative approval store and assigns the owner,
retain the workflow evidence but do not edit `release_gate.eligible`. A failed or
rejected candidate remains useful immutable evidence and requires a new workflow
run after any source, lock, workflow, or policy change.

## Current checkpoint

GitHub `main` reached commit `84cd1b004140c8b0b94c79356cdd38ecc338fecc`.
CI run `32948880290` passed Python, web, and AutoGluon. Batch and Evidently built
and passed network-disabled acceptance, then failed only the vulnerability gate:
36 Debian HIGH/CRITICAL findings have no fixed version, while four Python
findings came from build tooling left in the runtime image. Trivy identified the
old `msgpack`/`setuptools` records from pip's embedded vendored-dependency SBOM;
the other two came from setuptools' vendored packages. The next local
remediation removes pip, setuptools, and wheel from every final worker runtime,
keeps the patched runtime `msgpack`, and passes all validators plus the full
suite. It still needs authoritative Linux CI. The unfixed Debian findings require
an explicit product/engineering policy decision; the tracked LGPL/CC-BY reviews
and named release owner also remain open. No release workflow has run and every
runtime manifest remains `eligible: false`.

Official operational references:

- <https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow>
- <https://docs.github.com/en/actions/how-tos/secure-your-work/use-artifact-attestations/use-artifact-attestations>
- <https://github.com/aquasecurity/trivy/discussions/11031>
