"""Environment-selected experiment-tracking dependency."""

import os

from fastapi import Depends

from nunmai_adapters.artifacts import ArtifactStore
from nunmai_adapters.tracking import (
    ExperimentTracker,
    LocalEvidenceExperimentTracker,
    MlflowRestExperimentTracker,
)
from nunmai_api.artifact_dependencies import get_artifact_store


def get_experiment_tracker(
    artifact_store: ArtifactStore = Depends(get_artifact_store),
) -> ExperimentTracker:
    tracking_uri = os.getenv("NUNMAI_MLFLOW_TRACKING_URI", "").strip()
    if not tracking_uri:
        return LocalEvidenceExperimentTracker(artifact_store)
    timeout_raw = os.getenv("NUNMAI_MLFLOW_TIMEOUT_SECONDS", "10").strip() or "10"
    try:
        timeout_seconds = float(timeout_raw)
    except ValueError as exc:
        raise RuntimeError("NUNMAI_MLFLOW_TIMEOUT_SECONDS must be numeric") from exc
    bearer_token = os.getenv("NUNMAI_MLFLOW_BEARER_TOKEN", "").strip() or None
    return MlflowRestExperimentTracker(
        artifact_store,
        tracking_uri,
        timeout_seconds=timeout_seconds,
        bearer_token=bearer_token,
    )
