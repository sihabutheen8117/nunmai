# Evidently Worker Runtime

## Purpose

The monitoring service must not import Evidently's runtime graph inside the
FastAPI control plane. The isolated worker supplies the reviewed Evidently 0.7.21
engine behind `EvidentlyMonitoringEngine` and emits a native JSON snapshot into
the existing tenant-scoped immutable artifact boundary.

This runtime computes evidence only. A drift or performance result cannot start
retraining, promote a model, roll back a revision, or authorize traffic.

## Reproducible runtime

The production target is Linux/AMD64 on CPython 3.13.15. Direct inputs pin
Evidently 0.7.21, NumPy 2.5.1, pandas 3.0.5, and Pydantic 2.13.4. The dedicated
lock resolves those inputs to 75 exact packages and retains 1,630 SHA-256
distribution hashes. Evidently remains absent from the control-plane lock.

The image boundary:

- pins `python:3.13.15-slim-bookworm` by its Linux/AMD64 platform digest;
- installs binary distributions only with `--require-hashes`;
- runs `pip check` and verifies the imported Evidently version at build time;
- caps common numerical thread pools;
- runs under numeric UID/GID 10001; and
- contains only the monitoring adapter and bounded acceptance entry point.

Evidently 0.7.21 declares Python 3.10 or newer and publishes classifiers through
Python 3.13: <https://pypi.org/project/evidently/0.7.21/>. The fixture follows the
official report, `DataDriftPreset`, and classification data-definition APIs:
<https://docs.evidentlyai.com/docs/library/report>,
<https://docs.evidentlyai.com/metrics/preset_data_drift>, and
<https://docs.evidentlyai.com/metrics/preset_classification>.

## Gates

Run the zero-install static gate from the control-plane environment:

```powershell
python scripts\validate_evidently_worker.py
```

It rejects mutable requirements, missing hashes, changed critical pins, a
changed base-image digest, root execution, missing binary/hash enforcement,
adapter preset drift, and stale artifact fingerprints in
`runtime-manifest.json`.

The live gate creates a deterministic 240-row reference window and a separate
160-row shifted current window, runs both reviewed presets through the real
adapter, validates the native snapshot envelope, and emits only compact JSONL
evidence. The native report itself is not printed.

```powershell
docker build --file apps/worker/evidently/Dockerfile --tag nunmai-evidently-worker:local .
docker run --rm --network none --cpus 2 --memory 2g nunmai-evidently-worker:local
```

CI performs the build and live run without execution-time network access,
generates CycloneDX SBOM/license evidence with a full-SHA-pinned Trivy action,
blocks HIGH or CRITICAL image findings, and retains the results as short-lived
workflow artifacts.

The separate release workflow publishes only a source-SHA tag to GHCR, addresses
the image by the registry digest returned from the build, attaches BuildKit SBOM
and maximum provenance, repeats acceptance and vulnerability checks against that
digest, applies and verifies a keyless Cosign signature, and adds a GitHub OIDC
artifact attestation. A release owner must still review the generated license
evidence before changing `release_gate.eligible` in the manifest. The workflow
now retains the immutable image identity and Cosign verification JSON, grants the
required artifact-metadata permission, and pins every release action to a full
commit SHA. See `RELEASE_EXECUTION_RUNBOOK.md` for dispatch and owner review.

## Verification status

On 2026-08-25 the fixture passed on Windows AMD64, CPython 3.13.15, and
Evidently 0.7.21 using a temporary 76-package, hash-verified Windows lock.
`uv pip check` found the environment compatible. Both presets completed and
produced a 4,973-byte snapshot with SHA-256
`e841e8144abc0ff56fc83ebe0e74587d08e78bf6ad83be4d00e5294b284a1b91`.
The temporary environment and platform lock are ignored development artifacts.

The pinned image also built and passed on the same date under Docker Desktop
4.87.0 with Linux/AMD64 Engine 29.7.2. It ran as UID/GID 10001 with no network,
two CPUs, and 2 GiB memory on CPython 3.13.15 and produced the same row counts,
snapshot size, and snapshot SHA-256 as the Windows proof. The local image ID is
`sha256:d46ab942f84032c110f72f852d9d29094b90b826ffe30a27108453a4f10c7f17`;
it is a local build identity, not a published registry digest or release attestation.

The manifest remains deliberately `eligible: false` until Linux CI and the release
workflow run successfully, the image passes the vulnerability policy, a release
owner approves generated license evidence, and the published registry digest has
a verified signature and attestation. Local container evidence is not production
provenance.
