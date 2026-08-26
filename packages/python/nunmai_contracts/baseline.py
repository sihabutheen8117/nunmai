"""Immutable contracts for a retained binary-classification baseline experiment."""

from datetime import datetime
from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from nunmai_contracts.prepared_dataset import PreparedArtifact, PreparedPartitionKind
from nunmai_contracts.source_snapshot import ID, SHA256


class StrictModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        allow_inf_nan=False,
    )


class BaselineAlgorithm(StrEnum):
    LOGISTIC = "logistic"


class ExperimentTrackingBackend(StrEnum):
    LOCAL_EVIDENCE = "local_evidence"
    MLFLOW_REST = "mlflow_rest"


class BinaryClassificationMetrics(StrictModel):
    partition: PreparedPartitionKind
    row_count: int = Field(gt=0)
    positive_count: int = Field(gt=0)
    negative_count: int = Field(gt=0)
    threshold: float = Field(ge=0, le=1)
    roc_auc: float = Field(ge=0, le=1)
    pr_auc: float = Field(ge=0, le=1)
    brier_score: float = Field(ge=0, le=1)
    log_loss: float = Field(ge=0)
    accuracy: float = Field(ge=0, le=1)
    true_positive: int = Field(ge=0)
    false_positive: int = Field(ge=0)
    true_negative: int = Field(ge=0)
    false_negative: int = Field(ge=0)
    business_cost: float = Field(ge=0)

    @model_validator(mode="after")
    def validate_counts(self) -> Self:
        if self.positive_count + self.negative_count != self.row_count:
            raise ValueError("metric class counts must equal row_count")
        if (
            self.true_positive
            + self.false_positive
            + self.true_negative
            + self.false_negative
            != self.row_count
        ):
            raise ValueError("confusion-matrix counts must equal row_count")
        if self.true_positive + self.false_negative != self.positive_count:
            raise ValueError("positive confusion counts do not match positive_count")
        if self.true_negative + self.false_positive != self.negative_count:
            raise ValueError("negative confusion counts do not match negative_count")
        return self


class LogisticHyperparameters(StrictModel):
    optimizer: Literal["adam"] = "adam"
    learning_rate: float = Field(gt=0, le=1)
    l2_regularization: float = Field(ge=0, le=1)
    batch_size: int = Field(gt=0)
    max_epochs: int = Field(gt=0, le=10_000)
    tolerance: float = Field(gt=0)
    random_seed: int = Field(ge=0, le=2**32 - 1)


class BaselineExperimentManifest(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    experiment_id: str = Field(pattern=rf"^exp_{ID}$")
    training_run_id: str = Field(pattern=rf"^run_{ID}$")
    model_version_id: str = Field(pattern=rf"^mdl_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    plan_id: str = Field(pattern=rf"^pln_{ID}$")
    preparation_run_id: str = Field(pattern=rf"^run_{ID}$")
    prepared_manifest_sha256: str = Field(pattern=SHA256)
    plan_sha256: str = Field(pattern=SHA256)
    partition_sha256s: dict[PreparedPartitionKind, str]
    algorithm: Literal[BaselineAlgorithm.LOGISTIC] = BaselineAlgorithm.LOGISTIC
    trainer_version: str = Field(min_length=1, max_length=80)
    hyperparameters: LogisticHyperparameters
    converged: bool
    completed_epochs: int = Field(gt=0)
    final_training_loss: float = Field(ge=0)
    selected_threshold: float = Field(ge=0, le=1)
    threshold_selected_on: Literal[PreparedPartitionKind.VALIDATION] = (
        PreparedPartitionKind.VALIDATION
    )
    metrics: list[BinaryClassificationMetrics] = Field(min_length=3, max_length=3)
    test_evaluated_once: Literal[True] = True
    explanation_method: Literal["standardized_logistic_coefficients"] = (
        "standardized_logistic_coefficients"
    )
    model_state: Literal["registered"] = "registered"
    tracking_backend: ExperimentTrackingBackend = (
        ExperimentTrackingBackend.LOCAL_EVIDENCE
    )
    tracking_experiment_id: str | None = Field(default=None, min_length=1, max_length=128)
    tracking_run_id: str | None = Field(default=None, min_length=1, max_length=128)
    model_artifact: PreparedArtifact
    signature_artifact: PreparedArtifact
    metrics_artifact: PreparedArtifact
    manifest_uri: str = Field(min_length=1, max_length=1000)
    code_image_digest: str = Field(pattern=rf"^sha256:[0-9a-f]{{64}}$")
    authorized_at: datetime
    created_at: datetime
    created_by: str = Field(pattern=rf"^(usr|svc)_{ID}$")

    @model_validator(mode="after")
    def validate_manifest(self) -> Self:
        if self.authorized_at.tzinfo is None or self.created_at.tzinfo is None:
            raise ValueError("baseline timestamps must be timezone-aware")
        if self.created_at < self.authorized_at:
            raise ValueError("baseline creation cannot precede authorization")
        if set(self.partition_sha256s) != set(PreparedPartitionKind):
            raise ValueError("baseline must bind all prepared partitions")
        metric_partitions = [item.partition for item in self.metrics]
        if set(metric_partitions) != set(PreparedPartitionKind) or len(set(metric_partitions)) != 3:
            raise ValueError("baseline requires one metric set per partition")
        if any(item.threshold != self.selected_threshold for item in self.metrics):
            raise ValueError("all partition metrics must use the selected threshold")
        has_remote_ids = (
            self.tracking_experiment_id is not None and self.tracking_run_id is not None
        )
        if self.tracking_backend == ExperimentTrackingBackend.MLFLOW_REST:
            if not has_remote_ids:
                raise ValueError("MLflow tracking requires experiment and run IDs")
        elif self.tracking_experiment_id is not None or self.tracking_run_id is not None:
            raise ValueError("local evidence cannot contain remote tracking IDs")
        experiment_prefix = experiment_artifact_prefix(
            self.organization_id,
            self.project_id,
            self.experiment_id,
        )
        model_prefix = model_artifact_prefix(
            self.organization_id,
            self.project_id,
            self.model_version_id,
        )
        if self.manifest_uri != f"{experiment_prefix}manifest.json":
            raise ValueError("experiment manifest URI is not canonical")
        if self.metrics_artifact.uri != f"{experiment_prefix}metrics.json":
            raise ValueError("metrics artifact URI is not canonical")
        if self.model_artifact.uri != f"{model_prefix}model.json":
            raise ValueError("model artifact URI is not canonical")
        if self.signature_artifact.uri != f"{model_prefix}signature.json":
            raise ValueError("signature artifact URI is not canonical")
        if any(
            item.media_type != "application/json"
            for item in (
                self.model_artifact,
                self.signature_artifact,
                self.metrics_artifact,
            )
        ):
            raise ValueError("baseline evidence artifacts must be JSON")
        return self


def experiment_artifact_prefix(
    organization_id: str,
    project_id: str,
    experiment_id: str,
) -> str:
    return (
        f"nunmai://tenants/{organization_id}/projects/{project_id}/"
        f"experiments/{experiment_id}/"
    )


def model_artifact_prefix(
    organization_id: str,
    project_id: str,
    model_version_id: str,
) -> str:
    return (
        f"nunmai://tenants/{organization_id}/projects/{project_id}/"
        f"models/{model_version_id}/"
    )
