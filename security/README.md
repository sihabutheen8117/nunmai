# Supply-chain policy and evidence

Nunmai generates a deterministic dependency inventory, license decision report,
and SPDX 2.3 JSON SBOM from `requirements.lock`, `package-lock.json`, all direct
Python/npm manifests, and `security/license-policy.json`.

```powershell
.\.venv\Scripts\python.exe scripts\generate_supply_chain.py
.\.venv\Scripts\python.exe scripts\generate_supply_chain.py --check
```

The check fails when:

- a direct dependency is not pinned to an exact version;
- a direct dependency and lock disagree;
- a locked package lacks version or license metadata;
- a Python lock entry lacks a reviewed license expression;
- a license is blocked or has no policy decision;
- a review-required package lacks an exact tracked exception;
- an exception no longer matches the lock; or
- a generated inventory, report, or SBOM is stale.

## Current legal-review boundary

The generated report is intentionally `release_ready: false`. Psycopg's LGPL
declaration, optional Sharp/libvips packages with LGPL-containing declarations,
and `caniuse-lite` attribution obligations have tracked, release-blocking reviews.
These records are screening controls, not legal advice or approval. A release owner
must replace pending status with documented legal decisions and required notices
before beta distribution.

The npm lock contains optional artifacts for several platforms. They remain in the
inventory because a lock-level SBOM should not pretend they do not exist; the later
image SBOM must record only what the concrete built image actually contains.

The current worker-CVE and license decision boundary, alternative-base evidence,
and required named-owner fields are summarized in
[`docs/product/RELEASE_GATE_DECISION_PACKET.md`](../docs/product/RELEASE_GATE_DECISION_PACKET.md).
That packet does not approve an exception or change release eligibility.

## Artifact scope and limitations

- `generated/dependency-inventory.json` is the normalized lock inventory.
- `generated/license-report.json` summarizes license status and release blockers.
- `generated/sbom.spdx.json` is a deterministic SPDX 2.3 package SBOM with purls
  and flattened `DEPENDS_ON` relationships.
- Python license expressions are reviewed from installed distribution metadata and
  recorded explicitly because `requirements.lock` does not carry license fields.
- npm license expressions and download locations come from `package-lock.json`.
- `licenseConcluded` remains `NOASSERTION`; the generator records declared metadata
  and does not claim source-file legal analysis.
- This source-lock SBOM does not replace vulnerability scanning, image SBOMs,
  signature verification, or legal review. Those become separate release evidence.

Format references: [SPDX 2.3](https://spdx.github.io/spdx-spec/v2.3/) and the
[Python core metadata license-expression specification](https://packaging.python.org/en/latest/specifications/core-metadata/#license-expression).

## Local container-image inventory

`container-images.json` records the exact version tags and upstream source/license
metadata for the images referenced by the local Compose profile. Tests require the
Compose and inventory image sets to match and reject `latest` tags. This inventory
is deliberately `release_eligible: false`: tags are not immutable digests, and no
image SBOM, vulnerability scan, signature, or provenance verification has been
collected yet.
