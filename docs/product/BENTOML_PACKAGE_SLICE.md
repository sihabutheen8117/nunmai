# Accepted-Candidate BentoML Package Slice

Status: release path implemented; tagged CI execution and owner review pending

## Purpose

This slice turns exactly one authoritatively `accepted` AutoGluon candidate into
an immutable, parity-validated BentoML package and OCI image record. Packaging is
a non-traffic deployment state. It cannot promote a champion, start a serving
revision, or authorize production predictions.

The implementation targets BentoML 1.4.39 and its current class-based Service,
`build`, `export`, and `containerize` interfaces. The Bento build resolves and
retains a dependency lock, and the package manifest binds that lock, the exported
Bento, and the OCI image digest.

## API and lifecycle

- `POST /v1/projects/{project_id}/candidate-experiments/{experiment_id}/package`
  requires an idempotency key and an authoritative model state of `accepted` plus
  its exact immutable acceptance transition.
- `GET /v1/projects/{project_id}/model-packages` lists tenant-scoped retained
  package evidence.
- A successful result has state `package_validated` and always records
  `production_traffic_authorized: false`.
- One immutable package is allowed per accepted model in this slice. Exact retries
  reuse it before reading probes or invoking BentoML again.

Migration `0009_model_packages.sql` adds append-only, forced-RLS package evidence
linked to the project, candidate experiment, accepted model version, prepared
dataset, and candidate-acceptance transition. Publication locks the model row,
requires it still be `accepted`, checks the exact transition fingerprint, then
inserts the package and chained `deployment.packaged` audit event atomically.

## Source and signature gates

The service re-reads and verifies every referenced immutable manifest and artifact
before packaging. The package must bind:

- the full nominated candidate manifest and its fingerprint;
- the full accepted transition and its fingerprint;
- the exact prepared manifest and partition hashes;
- the candidate deployment-clone ZIP and model signature;
- the training-only fitted transformer;
- selected model, engine version, feature order, and validation-selected threshold;
- deterministic service/preprocessor source hashes;
- Bento tag, dependency-lock hash, package hash, worker image identity, and OCI
  image reference pinned by digest.

Missing, tampered, cross-project, rejected, merely nominated, or inconsistently
accepted evidence fails before the packaging adapter is called.

## Preprocessing and prediction parity

The package owns the same frozen inference transformer used by approved
preparation. Its public service boundary accepts the raw source feature columns,
rejects missing or extra fields, applies only the supported typed transformations,
orders the resulting numeric model features exactly as the candidate signature,
and then calls the retained AutoGluon deployment clone.

Packaging creates three bounded synthetic rows from transformer metadata. It does
not use or retain tenant row values. The source transformer and packaged
transformer must produce the same finite feature matrix within `1e-12`. The
source model and packaged model must then produce probabilities within `1e-12`
and identical thresholded classes. Only row/feature counts, hashes, maximum
deltas, mismatch count, and pass flags are retained; raw probes and probability
vectors are not stored in the manifest or parity artifact.

The inference compiler currently supports exactly the preparation slice's
numeric/median, string/one-hot with all-zero unknowns, Boolean ordinal, and
date/datetime ordinal behavior. Nulls are accepted only where the frozen training
transformer retained an imputation value.

## BentoML worker boundary

`BentoMLCliPackager` lazy-checks the exact BentoML runtime, creates a temporary
minimal build context, builds and exports a Bento with a deterministic tag,
containerizes it for `linux/amd64`, reads the builder-provided image ID, and
inspects the exported archive without unsafe extraction. The package must contain
one exact model ZIP, signature, transformer, service source, preprocessor source,
and resolved requirements lock. Ambiguous members, absolute/traversal paths,
runtime drift, missing locks, or build failures return controlled error codes.

Docker is now available and the isolated scoring image contains the exact pinned
BentoML/AutoGluon runtime. Its live Linux fixture executes the embedded package,
starts the generated service, calls `/v1/predict`, and proves feature and
probability parity with zero delta.

The dedicated `bentoml-packager-release.yml` workflow now exercises the separate
`BentoMLCliPackager` containerization path on a Linux runner's Docker engine. It
installs the hash-locked runtime, trains only a bounded synthetic fixture, builds
and inspects the exported Bento, publishes the generated image by immutable
registry digest, and exercises `/v1/predict` from inside that published image
with external networking disabled. The release then retains SBOM/license and
vulnerability evidence, rejects HIGH or CRITICAL findings, signs and verifies
the digest with GitHub OIDC, and adds registry provenance attestation. The
ephemeral synthetic rows and expected probabilities are deleted before evidence
upload. The workflow never mounts a host Docker socket into an application
container and never authorizes production traffic.

The path remains release-ineligible until the release workflow succeeds and its
retained evidence receives the required owner review.
All release actions are full-SHA pinned; dispatch and digest-specific review are
defined in `RELEASE_EXECUTION_RUNBOOK.md`.

Official interface references used for the adapter design:

- <https://docs.bentoml.com/en/latest/get-started/packaging-for-deployment.html>
- <https://docs.bentoml.com/en/latest/build-with-bentoml/services.html>
- <https://docs.bentoml.com/en/latest/reference/bentoml/cli.html>

## Boundaries and next step

The follow-on traceable batch slice consumes this exact package and retains
prediction/output manifests, progress, download, and lineage in the guided UI;
see `docs/product/BATCH_PREDICTION_SLICE.md`. Its durable Dagster path now passes
locally through PostgreSQL and S3, but it does not create a deployment revision,
production-promotion approval, champion alias change, canary, health/load result,
or rollback. Production promotion follows only after the serving and
supply-chain gates close.
