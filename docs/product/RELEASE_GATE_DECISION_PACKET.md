# Release Gate Decision Packet

Status: release owner assigned; awaiting security decision and legal review

Date: 2026-08-26 (Asia/Calcutta)

## Decision requested

The accountable release owner is assigned. Record the remaining decisions for:

1. the 36 unfixed Debian HIGH/CRITICAL occurrences in the current worker images;
2. the five grouped, release-blocking license reviews representing 17 locked
   dependencies; and
3. the preferred manual dispatch authority after those gates close.

This packet is a decision aid, not an approval, legal advice, release evidence,
or authority to change `release_gate.eligible`. A bounded vulnerability exception
would weaken a required acceptance gate and therefore needs an ADR plus product
and engineering approval under the master plan.

## Authoritative engineering evidence

- Worker source revision:
  `2e90b7e91befbf1f5d4bef7d2bf890414e2ed6c8`.
- [CI run `32950082804`](https://github.com/sihabutheen8117/nunmai/actions/runs/32950082804)
  passes Python, web, AutoGluon, both remaining worker builds, and both
  network-disabled acceptance runs.
- Batch and Evidently fail only Trivy's enforced vulnerability step. Each final
  image has 36 Debian occurrences: 31 HIGH, 5 CRITICAL, no available fixed
  versions, and zero Python-package findings.
- `ignore-unfixed` remains `false`; no CVE, file, package, status, or analyzer is
  excluded.
- All 219 local tests pass, with four expected opt-in integration skips. All four
  release validators and the deterministic 123-dependency supply-chain check pass
  structurally; the license report intentionally remains `release_ready: false`.
- No release workflow, GHCR publication, signature, attestation, production
  action, or eligibility change has occurred.

## Base-image engineering comparison

The normalized comparison is retained in
[`security/base-image-evaluation.json`](../../security/base-image-evaluation.json).
It uses Trivy 0.70.0 with the database updated at
`2026-08-26T07:03:22.527318236Z`, HIGH/CRITICAL severity, and
`ignore-unfixed=false`.

| Candidate | Runtime Python | HIGH | CRITICAL | Unfixed | Gate result |
| --- | ---: | ---: | ---: | ---: | --- |
| Current worker images on Python slim/Bookworm | 3.13.15 | 31 | 5 | 36 | fail |
| Official Python slim/Trixie base | 3.13.15 | 18 | 3 | 16 | fail |
| Google distroless Python 3/Debian 13 | 3.13.5 | 17 | 0 | 16 | fail |

Google documents that its Debian 13 Python image contains Python 3.13, has no
shell, and should use a compatible `python:3.13-slim-trixie` build stage. The
scanned distroless digest eliminates critical findings but is not a drop-in
replacement: it changes the exact interpreter patch version, paths, runtime
contents, and build topology, and it still fails the current gate.

Official references:

- [Distroless Python contents and compatibility](https://github.com/GoogleContainerTools/distroless/blob/main/python3/README.md)
- [Distroless supported images and security updates](https://github.com/GoogleContainerTools/distroless)
- [Official Python 3.13 slim/Trixie Dockerfile](https://github.com/docker-library/python/blob/master/3.13/slim-trixie/Dockerfile)
- [Chainguard Python versions and access boundary](https://images.chainguard.dev/directory/image/python/versions)

The distroless findings are consistent with Debian's current tracker. For
example, Debian marks the Trixie ncurses and SQLite issues as vulnerable but
minor/no-DSA, while its packaged Python 3.13 remains vulnerable to issues already
fixed in upstream 3.13.15. Those upstream classifications help review context but
do not override the existing Nunmai release gate.

Debian references:

- [CVE-2025-69720](https://security-tracker.debian.org/tracker/CVE-2025-69720)
- [CVE-2026-11822](https://security-tracker.debian.org/tracker/CVE-2026-11822)
- [CVE-2026-11824](https://security-tracker.debian.org/tracker/CVE-2026-11824)
- [CVE-2026-11940](https://security-tracker.debian.org/tracker/CVE-2026-11940)
- [CVE-2026-14456](https://security-tracker.debian.org/tracker/CVE-2026-14456)
- [CVE-2026-15308](https://security-tracker.debian.org/tracker/CVE-2026-15308)
- [CVE-2026-7210](https://security-tracker.debian.org/tracker/CVE-2026-7210)

## Security decision paths

### A. Keep release blocked

Retain the current image and gate until Debian or the selected base publishes
fixed packages. This requires no policy or architecture change and produces no
release candidate.

### B. Authorize a base-runtime migration spike

Approve a bounded engineering spike for a digest-pinned, shell-free runtime such
as distroless or an access-controlled minimal provider. The spike must preserve
Python/ABI compatibility, hash locks, non-root execution, exact SBOM visibility,
network-disabled acceptance, and the zero-unreviewed-HIGH/CRITICAL gate. The
current distroless image is not itself sufficient because 16 unfixed HIGH
occurrences remain.

### C. Approve a bounded vulnerability decision

Create an ADR and a machine-readable, digest-scoped VEX/exception record for
individually reviewed findings only. It must name the owner, exact image digest,
source revision, affected component, applicability analysis, compensating
controls, expiry, re-review trigger, and approvers. Do not use a blanket
`ignore-unfixed=true` setting: it would also hide new, unreviewed findings.

No path is selected by this document. Path C cannot proceed from an informal or
anonymous approval.

## License decision scope

The five review groups in `security/license-policy.json` represent 17 current
lock entries:

| Review group | Locked entries | Current artifact scope | Required decision |
| --- | ---: | --- | --- |
| `psycopg*` 3.3.4 / LGPL-3.0-only | 2 | Batch worker and BentoML packager inputs | Distribution obligations, notices, and approval or rejection |
| `@img/sharp-libvips-*` 1.3.2 / LGPL-3.0-or-later | 10 optional | Web npm lock; platform selection occurs at install/build | Artifact-scoped packaging and notice decision |
| `@img/sharp-*` 0.35.3 combined expression | 3 optional Windows entries | Web npm lock | Artifact-scoped packaging and notice decision |
| `@img/sharp-wasm32` 0.35.3 combined expression | 1 optional | Web npm lock | Artifact-scoped packaging and notice decision |
| `caniuse-lite` 1.0.30001809 / CC-BY-4.0 | 1 transitive | Web build/runtime dependency graph | Attribution and distribution decision |

The npm findings do not appear in the Python worker locks. The release owner and
legal reviewer must explicitly decide whether approval is candidate-specific or
monorepo-global; tooling must not infer that policy. Image-specific SBOM review
remains required even after these source-lock decisions.

## Required owner record

Release owner declared by the project maintainer on 2026-08-26:
`Sihabutheen Haq - Project maintainer and release owner`.

Copy this block into the authoritative approval store selected by the project:

```text
release_owner_name: Sihabutheen Haq
release_owner_role_and_authority: Project maintainer and release owner
security_reviewer_name:
legal_reviewer_name:
authoritative_record_url_or_id:

source_commit: 2e90b7e91befbf1f5d4bef7d2bf890414e2ed6c8
security_path_selected: A | B | C
security_decision_and_scope:
exception_ids_and_expiry_if_any:
compensating_controls_if_any:

psycopg_group_decision:
sharp_libvips_group_decision:
sharp_native_group_decision:
sharp_wasm_group_decision:
caniuse_lite_group_decision:
required_notices_and_distribution_actions:

dispatch_authorized: false
dispatch_method: GitHub REST workflow_dispatch at the approved full commit SHA
decision_timestamp:
approver_signatures_or_audit_references:
```

`dispatch_authorized` must remain false until every required field is complete.
After authorization, the operator records each run URL and `headSha`, reviews the
digest-specific evidence, and obtains a separate terminal approval or rejection.
