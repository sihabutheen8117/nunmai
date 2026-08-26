# MLflow Experiment-Tracking Slice

## Outcome

Nunmai can mirror a retained baseline experiment to an MLflow tracking server
without making the MLflow Python SDK a control-plane dependency. The authoritative
contract remains the immutable Nunmai experiment manifest and PostgreSQL model
record; MLflow is a searchable tracking projection, not the governance authority.

## Configuration

When `NUNMAI_MLFLOW_TRACKING_URI` is unset, baseline execution uses the immutable
local-evidence tracker. When it is set to an HTTP(S) tracking origin, Nunmai uses
the MLflow REST adapter. `NUNMAI_MLFLOW_TIMEOUT_SECONDS` defaults to 10. An optional
`NUNMAI_MLFLOW_BEARER_TOKEN` must be injected by the environment or secret store
and must never be committed or placed in the tracking URI.

The checked-in local Compose profile exposes MLflow at
`http://127.0.0.1:5000`. Its local server has no authentication and is suitable
only for loopback development. Staging and production require TLS, workload
identity or a secret-sourced bearer token, network restriction, and tenant-aware
MLflow authorization.

## REST mapping

The adapter uses MLflow's stable tracking REST resources:

1. get or create `nunmai/{organization_id}/{project_id}` with immutable tenant
   tags;
2. search for a run tagged with the deterministic Nunmai experiment ID;
3. create the run when absent;
4. log one batch of safe parameters, aggregate metrics, and lineage tags;
5. mark the run `FINISHED`; and
6. persist the final Nunmai manifest last with the returned MLflow experiment and
   run IDs.

The run contains algorithm/hyperparameter values, opaque lineage IDs, artifact and
partition SHA-256 values, code identity, selected threshold, convergence evidence,
and train/validation/test aggregate metrics. It does not contain source rows,
prepared rows, category values, credentials, or raw model artifacts. Canonical
Nunmai artifact URIs and hashes let authorized platform code resolve the protected
artifacts through the Nunmai artifact boundary.

## Retry and failure behavior

- MLflow parameters and tags are written with identical immutable values on a
  retry; metrics may be appended by MLflow but carry the same timestamp, step, and
  value.
- A completed local manifest is accepted only if its referenced MLflow run is
  `FINISHED` and has the same tenant, project, preparation, code, and final manifest
  fingerprint.
- A remote run created before a local publication failure can be recovered from
  its retained timestamps and fingerprint.
- The authoritative repository record is checked before training. If its manifest
  is missing or mismatched, Nunmai fails closed instead of evaluating the test
  partition again.
- MLflow outage, malformed responses, duplicate remote runs, or lineage mismatch
  return a safe `503 experiment_tracking_failed`; no model registration or
  `model.registered` audit event is committed.

MLflow does not provide a uniqueness constraint for a tag value. A very narrow
concurrent race can therefore create duplicate remote runs; Nunmai detects that
state and blocks rather than choosing one. PostgreSQL and the immutable Nunmai
manifest still enforce exactly one authoritative baseline per preparation.

## Deliberate limits

- The adapter logs tracking metadata and aggregate metrics; it does not use the
  experimental MLflow logged-model API or make MLflow Model Registry authoritative.
- The stateful REST conformance fake remains the deterministic unit boundary. The
  local Compose MLflow service has also passed a real metadata-only create/reload
  round trip; that development check is not production authentication, durability,
  or release provenance.
- AutoGluon candidate runs will reuse this adapter, with parent/child run structure
  added only when the candidate contract is defined.
