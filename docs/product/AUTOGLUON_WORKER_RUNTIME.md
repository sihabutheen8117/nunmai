# AutoGluon Worker Runtime

Status: release workflow implemented; execution and owner approval pending.

## Purpose

The governed candidate service must not import heavyweight AutoML dependencies
inside the FastAPI control plane. The isolated worker supplies the reviewed
AutoGluon Tabular runtime behind `AutoGluonTabularTrainer` and exchanges only
Nunmai contracts, numeric arrays, immutable evidence, and deployment artifacts.

This boundary turns the previously conformance-tested adapter into an executable
engine path while preserving the product rule that accepted evidence is not the
same as permission to deploy.

## Reproducible runtime

The production target is Linux/AMD64 on CPython 3.13.15. Its direct inputs are
AutoGluon Tabular 1.6.1 with the LightGBM, CatBoost, and XGBoost extras plus the
candidate contract's Pydantic version. `requirements.lock` resolves those inputs
to 47 exact packages and retains 1,121 SHA-256 distribution hashes.

The image boundary:

- pins `python:3.13.15-slim-bookworm` by its Linux/AMD64 platform digest;
- installs only binary distributions with `--require-hashes`;
- runs `pip check` and imports every approved model-family dependency at build
  time;
- caps common numerical thread pools;
- runs under numeric UID/GID 10001; and
- contains only the candidate adapter, its contracts, and the acceptance entry
  point.

AutoGluon's official installation documentation describes the standalone
`autogluon.tabular` skeleton and the `lightgbm`, `catboost`, and `xgboost` extras:
<https://auto.gluon.ai/stable/install-modules.html>. The pinned distribution
supports Python 3.10 through 3.13:
<https://pypi.org/project/autogluon.tabular/1.6.1/>.

## Gates

Run the zero-install static gate from the control-plane environment:

```powershell
python scripts\validate_autogluon_worker.py
```

It rejects mutable requirements, missing hashes, changed critical pins, a changed
base-image digest, root execution, missing binary/hash enforcement, and stale
artifact fingerprints in `runtime-manifest.json`.

The live gate creates a deterministic 96-row binary training fixture and a
separate 32-row validation fixture. It trains the approved GBM family with a
two-candidate ceiling, predicts positive-class probabilities, requires finite
values in `[0, 1]`, retains feature importance, clones only the selected deployment
graph, rejects unsafe ZIP paths or cached training data, and emits compact JSON
evidence.

```powershell
docker build --file apps/worker/autogluon/Dockerfile --tag nunmai-autogluon-worker:local .
docker run --rm --network none --cpus 2 --memory 4g nunmai-autogluon-worker:local
```

CI performs that build and live run without execution-time network access and
retains the JSONL output as a short-lived workflow artifact.

`.github/workflows/autogluon-worker-release.yml` supplies the bounded release
path for manual dispatch or an `autogluon-worker-v*` tag. It publishes a
Linux/AMD64 GHCR digest with BuildKit SBOM/provenance, runs that exact digest
without network access, retains CycloneDX license and JSON vulnerability evidence,
enforces the HIGH/CRITICAL policy, signs and verifies with GitHub OIDC/Cosign,
adds a registry attestation, and preserves the evidence for 90 days.
All release actions are full-SHA pinned and the shared dispatch/owner-review
procedure is in `RELEASE_EXECUTION_RUNBOOK.md`.

## Verification status

On 2026-08-24 the live fixture passed on Windows AMD64, CPython 3.12.9, and
AutoGluon Tabular 1.6.1 using a temporary 48-package, hash-verified Windows lock.
It trained two models, selected `WeightedEnsemble_L2`, produced importance for all
three features, returned valid probabilities, and exported a 31,112-byte
deployment bundle. `uv pip check` found the installed environment compatible.

This is development evidence, not a release attestation. Prior local Docker
evidence from the separate durable scoring image exercised the same real
`AutoGluonTabularTrainer` on Linux/AMD64, but the dedicated candidate-worker
release workflow has not yet run. Its manifest deliberately remains
`eligible: false` until the digest-specific acceptance, SBOM and license-owner
decision, vulnerability policy, signature, attestation, and named approval are
all present.
