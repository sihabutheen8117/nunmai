"""Immutable batch-prediction job, output, and lineage contracts."""

from datetime import datetime
from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from nunmai_contracts.source_snapshot import ID, SHA256


class StrictModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        allow_inf_nan=False,
    )


class BatchPredictionState(StrEnum):
    SUCCEEDED = "succeeded"


class BatchPredictionPhase(StrEnum):
    SUBMITTED = "submitted"
    VALIDATING = "validating"
    SCORING = "scoring"
    SUCCEEDED = "succeeded"


class BatchInputArtifact(StrictModel):
    uri: str = Field(min_length=1, max_length=1000)
    media_type: Literal["text/csv"] = "text/csv"
    byte_size: int = Field(gt=0, le=10_000_000)
    sha256: str = Field(pattern=SHA256)
    row_count: int = Field(gt=0, le=50_000)
    columns: list[str] = Field(min_length=2, max_length=2002)
    entity_key_column: str = Field(min_length=1, max_length=200)
    event_time_column: str | None = Field(default=None, min_length=1, max_length=200)

    @model_validator(mode="after")
    def validate_columns(self) -> Self:
        if len(set(self.columns)) != len(self.columns):
            raise ValueError("batch input columns must be unique")
        if self.entity_key_column not in self.columns:
            raise ValueError("entity key must be present in batch input columns")
        if self.event_time_column is not None and (
            self.event_time_column not in self.columns
            or self.event_time_column == self.entity_key_column
        ):
            raise ValueError("event time must be a distinct batch input column")
        return self


class BatchOutputArtifact(StrictModel):
    uri: str = Field(min_length=1, max_length=1000)
    media_type: Literal["application/vnd.apache.parquet"] = (
        "application/vnd.apache.parquet"
    )
    byte_size: int = Field(gt=0)
    sha256: str = Field(pattern=SHA256)
    row_count: int = Field(gt=0, le=50_000)
    columns: list[Literal[
        "prediction_id",
        "entity_key",
        "event_time",
        "scored_at",
        "positive_probability",
        "predicted_positive",
        "deployment_id",
        "model_version_id",
        "package_manifest_sha256",
        "approval_id",
        "plan_id",
    ]] = Field(min_length=11, max_length=11)

    @model_validator(mode="after")
    def validate_canonical_columns(self) -> Self:
        if self.columns != BATCH_OUTPUT_COLUMNS:
            raise ValueError("batch output columns must use the canonical order")
        return self


BATCH_OUTPUT_COLUMNS = [
    "prediction_id",
    "entity_key",
    "event_time",
    "scored_at",
    "positive_probability",
    "predicted_positive",
    "deployment_id",
    "model_version_id",
    "package_manifest_sha256",
    "approval_id",
    "plan_id",
]


class BatchProgress(StrictModel):
    total_rows: int = Field(gt=0, le=50_000)
    completed_rows: int = Field(gt=0, le=50_000)
    percent_complete: Literal[100] = 100
    attempt_count: int = Field(default=1, ge=1, le=3)

    @model_validator(mode="after")
    def validate_complete(self) -> Self:
        if self.completed_rows != self.total_rows:
            raise ValueError("a succeeded batch must have completed every row")
        return self


class BatchPhaseTransition(StrictModel):
    phase: BatchPredictionPhase
    occurred_at: datetime
    completed_rows: int = Field(ge=0, le=50_000)

    @model_validator(mode="after")
    def validate_time(self) -> Self:
        if self.occurred_at.tzinfo is None:
            raise ValueError("batch phase timestamps must be timezone-aware")
        return self


class BatchPredictionTelemetry(StrictModel):
    row_count: int = Field(gt=0, le=50_000)
    positive_prediction_count: int = Field(ge=0, le=50_000)
    positive_prediction_rate: float = Field(ge=0, le=1)
    mean_positive_probability: float = Field(ge=0, le=1)
    minimum_positive_probability: float = Field(ge=0, le=1)
    maximum_positive_probability: float = Field(ge=0, le=1)
    execution_duration_ms: int = Field(ge=0)
    input_byte_size: int = Field(gt=0)
    output_byte_size: int = Field(gt=0)
    transformed_features_sha256: str = Field(pattern=SHA256)
    raw_rows_logged: Literal[False] = False
    prediction_values_logged: Literal[False] = False

    @model_validator(mode="after")
    def validate_aggregates(self) -> Self:
        if self.positive_prediction_count > self.row_count:
            raise ValueError("positive prediction count exceeds row count")
        expected_rate = self.positive_prediction_count / self.row_count
        if abs(self.positive_prediction_rate - expected_rate) > 1e-12:
            raise ValueError("positive prediction rate does not match counts")
        if not (
            self.minimum_positive_probability
            <= self.mean_positive_probability
            <= self.maximum_positive_probability
        ):
            raise ValueError("probability aggregates are inconsistent")
        return self


class BatchPredictionManifest(StrictModel):
    """A completed immutable batch whose rows remain tenant-scoped artifacts."""

    schema_version: Literal["1.0.0"] = "1.0.0"
    batch_job_id: str = Field(pattern=rf"^run_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    deployment_id: str = Field(pattern=rf"^dep_{ID}$")
    experiment_id: str = Field(pattern=rf"^exp_{ID}$")
    model_version_id: str = Field(pattern=rf"^mdl_{ID}$")
    plan_id: str = Field(pattern=rf"^pln_{ID}$")
    preparation_run_id: str = Field(pattern=rf"^run_{ID}$")
    acceptance_transition_id: str = Field(pattern=rf"^mst_{ID}$")
    approval_id: str = Field(pattern=rf"^apr_{ID}$")
    acceptance_decision_id: str = Field(pattern=rf"^apd_{ID}$")
    package_manifest_sha256: str = Field(pattern=SHA256)
    candidate_manifest_sha256: str = Field(pattern=SHA256)
    acceptance_transition_sha256: str = Field(pattern=SHA256)
    prepared_manifest_sha256: str = Field(pattern=SHA256)
    transformer_sha256: str = Field(pattern=SHA256)
    source_model_sha256: str = Field(pattern=SHA256)
    source_signature_sha256: str = Field(pattern=SHA256)
    package_image_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    runtime_name: Literal["bentoml_package"] = "bentoml_package"
    runtime_version: str = Field(min_length=1, max_length=80)
    input_artifact: BatchInputArtifact
    output_artifact: BatchOutputArtifact
    telemetry: BatchPredictionTelemetry
    state: Literal[BatchPredictionState.SUCCEEDED] = BatchPredictionState.SUCCEEDED
    progress: BatchProgress
    transitions: list[BatchPhaseTransition] = Field(min_length=4, max_length=4)
    submitted_at: datetime
    started_at: datetime
    completed_at: datetime
    requested_by: str = Field(pattern=rf"^(usr|svc)_{ID}$")
    executed_by: str = Field(pattern=rf"^svc_{ID}$")
    correlation_id: str = Field(min_length=1, max_length=120)
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9._:-]{16,200}$")
    production_traffic_authorized: Literal[False] = False

    @model_validator(mode="after")
    def validate_manifest(self) -> Self:
        if any(
            item.tzinfo is None
            for item in (self.submitted_at, self.started_at, self.completed_at)
        ):
            raise ValueError("batch timestamps must be timezone-aware")
        if not self.submitted_at <= self.started_at <= self.completed_at:
            raise ValueError("batch timestamps are not chronological")
        expected_phases = [
            BatchPredictionPhase.SUBMITTED,
            BatchPredictionPhase.VALIDATING,
            BatchPredictionPhase.SCORING,
            BatchPredictionPhase.SUCCEEDED,
        ]
        if [item.phase for item in self.transitions] != expected_phases:
            raise ValueError("batch transitions must use the canonical lifecycle")
        transition_times = [item.occurred_at for item in self.transitions]
        if transition_times != sorted(transition_times):
            raise ValueError("batch transition timestamps are not chronological")
        if (
            self.transitions[0].occurred_at != self.submitted_at
            or self.transitions[-1].occurred_at != self.completed_at
            or self.transitions[-1].completed_rows != self.input_artifact.row_count
            or self.progress.total_rows != self.input_artifact.row_count
            or self.output_artifact.row_count != self.input_artifact.row_count
            or self.telemetry.row_count != self.input_artifact.row_count
            or self.telemetry.input_byte_size != self.input_artifact.byte_size
            or self.telemetry.output_byte_size != self.output_artifact.byte_size
        ):
            raise ValueError("batch progress or telemetry does not match artifacts")
        prefix = batch_artifact_prefix(
            self.organization_id,
            self.project_id,
            self.batch_job_id,
        )
        if (
            self.input_artifact.uri != f"{prefix}input.csv"
            or self.output_artifact.uri != f"{prefix}predictions.parquet"
        ):
            raise ValueError("batch artifact URIs are not canonical")
        return self

    @property
    def manifest_uri(self) -> str:
        return (
            batch_artifact_prefix(
                self.organization_id,
                self.project_id,
                self.batch_job_id,
            )
            + "manifest.json"
        )


def batch_artifact_prefix(
    organization_id: str,
    project_id: str,
    batch_job_id: str,
) -> str:
    return (
        f"nunmai://tenants/{organization_id}/projects/{project_id}/"
        f"predictions/batches/{batch_job_id}/"
    )
