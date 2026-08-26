# Retained Logistic Baseline Slice

## Outcome

Nunmai can now train one deterministic, transparent binary-classification
baseline for an immutable prepared dataset and register it as an immutable model
version. Training is allowed only while the exact prediction design remains
independently approved and unexpired.

## API

- `POST /v1/projects/{project_id}/preparations/{preparation_run_id}/baseline`
  requires an `Idempotency-Key` and returns the retained experiment manifest.
- `GET /v1/projects/{project_id}/baseline-experiments` lists the project's
  tenant-scoped retained baselines.

One preparation run can have only one baseline experiment. The experiment,
training run, and model version identifiers are derived from the preparation
lineage and trainer version. Retrying with the same or another key returns the
same evidence; it does not train again or inspect the test partition again.

## Training and evaluation rules

The local worker verifies the prepared manifest and every partition checksum,
then:

1. learns numeric standardization and L2-regularized logistic coefficients from
   the training partition only;
2. uses a fixed seed and recorded Adam hyperparameters;
3. chooses the decision threshold on validation data only, minimizing the
   approved false-positive/false-negative business cost with deterministic tie
   breakers;
4. evaluates the frozen model and threshold once on the untouched test
   partition; and
5. retains train, validation, and test ROC AUC, PR AUC, Brier score, log loss,
   accuracy, confusion counts, and business cost.

The retained model JSON contains the standardization parameters, intercept,
coefficients, selected threshold, feature ordinals, positive class, and exact
prepared lineage. A separate signature describes numeric inputs and probability
and class outputs. Model, signature, metrics, and experiment manifest artifacts
are immutable and checksummed; the manifest is published last.

## Persistence and tracking boundary

Migration `0006_baseline_experiments.sql` adds append-only, forced-RLS experiment
evidence linked to the prepared dataset, prediction plan, and registered model
version. Model-version registration, experiment publication, and the typed
`model.registered` audit event occur in one repository transaction.

`ExperimentTracker` is the engine boundary. The zero-setup implementation stores
the immutable evidence through the local artifact store. When
`NUNMAI_MLFLOW_TRACKING_URI` is configured, the MLflow REST adapter creates or
reuses a tenant/project experiment, logs safe parameters, aggregate partition
metrics, and lineage hashes, finishes the run, and records the returned remote IDs
in the authoritative manifest. See `docs/product/MLFLOW_TRACKING_SLICE.md`.

## Deliberate limits

- Only approved binary classification with the logistic baseline is supported.
- Execution is synchronous and locally memory-bounded; it is not a Dagster job.
- Threshold selection is implemented, but no separate probability calibrator is
  fitted in this slice. Brier score and log loss retain calibration evidence.
- The registered baseline is not a production candidate or champion. Candidate
  comparison and human acceptance still come later.
- The next ML work is budgeted AutoGluon candidate training and comparison against
  this frozen baseline. BentoML belongs after a candidate has passed acceptance
  and promotion policy.
