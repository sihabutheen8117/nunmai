# Worker boundaries

This deployable contains isolated entry points for ingestion, profiling,
preparation, training, evaluation, batch prediction, and monitoring. Heavy data
and ML engines do not belong in the control-plane process.

The first approved boundary is `nunmai_adapters.SourceAdapter`. Snapshot workers
receive a validated source definition and compiled `SnapshotPlan`, resolve any
credential reference through injected secret infrastructure, write only below
the approved output prefixes, and publish `SnapshotManifest` last as the commit
marker. Native engine objects, exceptions, credentials, and connection strings
must not cross the adapter boundary.

## AutoGluon candidate runtime

`autogluon/` is the first heavyweight candidate worker boundary. It provides:

- direct dependency inputs and a fully resolved Linux/Python 3.13 lock;
- exact package pins with SHA-256 hashes and binary-only installation;
- a Python base image pinned by platform digest and a numeric non-root user;
- imports for the approved GBM, CAT, and XGB candidate families; and
- a bounded live-engine fixture that trains, predicts, explains, and exports a
  deployment-only model bundle through `AutoGluonTabularTrainer`.

Validate the immutable inputs without installing AutoGluon:

```powershell
.\.venv\Scripts\python.exe scripts\validate_autogluon_worker.py
```

Build and execute the real Linux worker acceptance gate:

```powershell
docker build --file apps/worker/autogluon/Dockerfile --tag nunmai-autogluon-worker:local .
docker run --rm --network none --cpus 2 --memory 4g nunmai-autogluon-worker:local
```

The AutoGluon release workflow can publish, scan, sign, verify, and attest an
immutable GHCR digest. The image is not release-eligible until that workflow runs
and the open requirements in `autogluon/runtime-manifest.json` are closed by
owner-approved evidence.

## Durable batch orchestration

`dagster_batch/nunmai_batch_worker/definitions.py` defines the
`nunmai_batch_prediction` job targeted by the control-plane Dagster adapter.
The job accepts only opaque tenant/project/job/attempt identifiers. It reloads
the immutable submission and exact package from authoritative persistence,
records `running`, and atomically records either the completed manifest or a
safe failed transition. Raw CSV content and credentials never enter Dagster
run config or tags.

`infra/compose/dagster/workspace.yaml` loads this gRPC code location in the local
profile. The separate batch-worker image now has a hash-locked
Dagster/AutoGluon/BentoML dependency set and passes both network-disabled parity
and durable PostgreSQL/SeaweedFS/Dagster acceptance. Its release workflow can
publish an immutable GHCR digest, scan it, sign and verify it with Cosign, and add
provenance attestation. The workflow has not yet produced owner-approved release
evidence, so the existing local proof remains development evidence. The shared
dispatch, evidence-review, and approval procedure is documented in
`../../docs/product/RELEASE_EXECUTION_RUNBOOK.md`.
