"""Delayed-label and immutable monitoring evidence contracts."""

from datetime import datetime
import re
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_serializer, model_validator

from nunmai_contracts.source_snapshot import ID, SHA256


class StrictModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        allow_inf_nan=False,
    )


class MonitoringArtifact(StrictModel):
    uri: str = Field(min_length=1, max_length=1000)
    media_type: Literal[
        "application/vnd.apache.parquet",
        "application/json",
    ]
    byte_size: int = Field(gt=0)
    sha256: str = Field(pattern=SHA256)


class LabelCoverage(StrictModel):
    prediction_count: int = Field(gt=0, le=50_000)
    labeled_count: int = Field(gt=0, le=50_000)
    coverage: float = Field(gt=0, le=1)

    @model_validator(mode="after")
    def validate_coverage(self) -> Self:
        if self.labeled_count > self.prediction_count or abs(
            self.coverage - self.labeled_count / self.prediction_count
        ) > 1e-12:
            raise ValueError("label coverage does not match counts")
        return self


class DelayedLabelBatchManifest(StrictModel):
    """One immutable, disjoint label increment for a completed prediction job."""

    schema_version: Literal["1.0.0", "1.1.0"] = "1.1.0"
    label_batch_id: str = Field(pattern=rf"^lbl_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    batch_job_id: str = Field(pattern=rf"^run_{ID}$")
    deployment_id: str = Field(pattern=rf"^dep_{ID}$")
    model_version_id: str = Field(pattern=rf"^mdl_{ID}$")
    plan_id: str = Field(pattern=rf"^pln_{ID}$")
    package_manifest_sha256: str = Field(pattern=SHA256)
    prediction_manifest_sha256: str = Field(pattern=SHA256)
    prediction_output_sha256: str = Field(pattern=SHA256)
    label_artifact: MonitoringArtifact
    manifest_uri: str = Field(min_length=1, max_length=1000)
    row_count: int = Field(gt=0, le=50_000)
    positive_count: int = Field(ge=0, le=50_000)
    negative_count: int = Field(ge=0, le=50_000)
    coverage: LabelCoverage
    sequence_number: int = Field(default=1, ge=1, le=50_000)
    previous_label_batch_id: str | None = Field(
        default=None,
        pattern=rf"^lbl_{ID}$",
    )
    previous_label_manifest_sha256: str | None = Field(
        default=None,
        pattern=SHA256,
    )
    cumulative_coverage: LabelCoverage | None = None
    earliest_observed_at: datetime
    latest_observed_at: datetime
    received_at: datetime
    requested_by: str = Field(pattern=rf"^(usr|svc)_{ID}$")
    created_by: str = Field(pattern=rf"^svc_{ID}$")
    correlation_id: str = Field(min_length=1, max_length=120)
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9._:-]{16,200}$")
    raw_rows_logged: Literal[False] = False

    @model_validator(mode="after")
    def validate_manifest(self) -> Self:
        if any(
            item.tzinfo is None
            for item in (
                self.earliest_observed_at,
                self.latest_observed_at,
                self.received_at,
            )
        ):
            raise ValueError("label timestamps must be timezone-aware")
        if self.earliest_observed_at > self.latest_observed_at:
            raise ValueError("label observation timestamps are not chronological")
        if self.positive_count + self.negative_count != self.row_count:
            raise ValueError("label class counts must equal row_count")
        if (
            self.coverage.labeled_count != self.row_count
            or self.label_artifact.media_type
            != "application/vnd.apache.parquet"
        ):
            raise ValueError("label artifact or coverage does not match label rows")
        if self.schema_version == "1.0.0":
            if (
                self.sequence_number != 1
                or self.previous_label_batch_id is not None
                or self.previous_label_manifest_sha256 is not None
                or self.cumulative_coverage is not None
            ):
                raise ValueError("legacy label manifests cannot contain increment lineage")
        else:
            if self.cumulative_coverage is None:
                raise ValueError("incremental label manifests require cumulative coverage")
            if (
                self.cumulative_coverage.prediction_count
                != self.coverage.prediction_count
                or self.cumulative_coverage.labeled_count < self.row_count
                or self.cumulative_coverage.coverage < self.coverage.coverage
            ):
                raise ValueError("cumulative label coverage is inconsistent")
            has_predecessor = self.previous_label_batch_id is not None
            if has_predecessor != (
                self.previous_label_manifest_sha256 is not None
            ) or has_predecessor != (self.sequence_number > 1):
                raise ValueError("label increment predecessor lineage is inconsistent")
        prefix = monitoring_artifact_prefix(
            self.organization_id,
            self.project_id,
            self.deployment_id,
        )
        expected = f"{prefix}labels/{self.label_batch_id}/"
        if (
            self.label_artifact.uri != f"{expected}labels.parquet"
            or self.manifest_uri != f"{expected}manifest.json"
        ):
            raise ValueError("label artifacts must use the canonical monitoring path")
        return self

    @model_serializer(mode="wrap")
    def serialize_versioned(self, handler):
        data = handler(self)
        if self.schema_version == "1.0.0":
            for field in (
                "sequence_number",
                "previous_label_batch_id",
                "previous_label_manifest_sha256",
                "cumulative_coverage",
            ):
                data.pop(field, None)
        return data


class FeatureDriftMetric(StrictModel):
    feature: str = Field(min_length=1, max_length=200)
    score: float = Field(ge=0)
    threshold: float = Field(gt=0)
    drift_detected: bool

    @model_validator(mode="after")
    def validate_detection(self) -> Self:
        if self.drift_detected != (self.score >= self.threshold):
            raise ValueError("feature drift decision does not match threshold")
        return self


class InputDriftSummary(StrictModel):
    method: Literal["psi"] = "psi"
    threshold: float = Field(default=0.2, gt=0)
    feature_count: int = Field(gt=0, le=2000)
    drifted_feature_count: int = Field(ge=0, le=2000)
    drifted_feature_share: float = Field(ge=0, le=1)
    dataset_drift_detected: bool
    top_features: list[FeatureDriftMetric] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def validate_summary(self) -> Self:
        if self.drifted_feature_count > self.feature_count or abs(
            self.drifted_feature_share
            - self.drifted_feature_count / self.feature_count
        ) > 1e-12:
            raise ValueError("input drift share does not match counts")
        if self.dataset_drift_detected != (self.drifted_feature_share >= 0.5):
            raise ValueError("dataset drift decision does not match drift share")
        if any(item.threshold != self.threshold for item in self.top_features):
            raise ValueError("feature drift thresholds do not match summary")
        return self


class PredictionDriftSummary(StrictModel):
    method: Literal["positive_rate_delta"] = "positive_rate_delta"
    reference_positive_rate: float = Field(ge=0, le=1)
    current_positive_rate: float = Field(ge=0, le=1)
    absolute_delta: float = Field(ge=0, le=1)
    threshold: float = Field(default=0.1, gt=0, le=1)
    drift_detected: bool

    @model_validator(mode="after")
    def validate_summary(self) -> Self:
        expected = abs(self.current_positive_rate - self.reference_positive_rate)
        if abs(self.absolute_delta - expected) > 1e-12:
            raise ValueError("prediction drift delta does not match rates")
        if self.drift_detected != (self.absolute_delta >= self.threshold):
            raise ValueError("prediction drift decision does not match threshold")
        return self


class MetricComparison(StrictModel):
    metric: Literal["roc_auc", "pr_auc", "brier_score", "log_loss", "accuracy"]
    reference_value: float = Field(ge=0)
    current_value: float = Field(ge=0)
    delta: float
    higher_is_better: bool

    @model_validator(mode="after")
    def validate_delta(self) -> Self:
        if abs(self.delta - (self.current_value - self.reference_value)) > 1e-12:
            raise ValueError("performance delta does not match metric values")
        if self.higher_is_better != (
            self.metric in {"roc_auc", "pr_auc", "accuracy"}
        ):
            raise ValueError("metric direction is invalid")
        return self


class PerformanceSummary(StrictModel):
    row_count: int = Field(gt=1, le=50_000)
    positive_count: int = Field(gt=0, le=50_000)
    negative_count: int = Field(gt=0, le=50_000)
    threshold: float = Field(ge=0, le=1)
    true_positive: int = Field(ge=0)
    false_positive: int = Field(ge=0)
    true_negative: int = Field(ge=0)
    false_negative: int = Field(ge=0)
    metrics: list[MetricComparison] = Field(min_length=5, max_length=5)

    @model_validator(mode="after")
    def validate_counts(self) -> Self:
        if self.positive_count + self.negative_count != self.row_count:
            raise ValueError("performance class counts do not match row_count")
        if (
            self.true_positive
            + self.false_positive
            + self.true_negative
            + self.false_negative
            != self.row_count
        ):
            raise ValueError("performance confusion counts do not match row_count")
        if self.true_positive + self.false_negative != self.positive_count:
            raise ValueError("positive confusion counts do not match labels")
        if self.true_negative + self.false_positive != self.negative_count:
            raise ValueError("negative confusion counts do not match labels")
        if [item.metric for item in self.metrics] != [
            "roc_auc",
            "pr_auc",
            "brier_score",
            "log_loss",
            "accuracy",
        ]:
            raise ValueError("performance metrics must use the canonical order")
        return self


class MonitoringReportManifest(StrictModel):
    """Aggregate report plus a retained native Evidently snapshot."""

    schema_version: Literal["1.0.0", "1.1.0"] = "1.1.0"
    monitoring_report_id: str = Field(pattern=rf"^mon_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    batch_job_id: str = Field(pattern=rf"^run_{ID}$")
    label_batch_id: str = Field(pattern=rf"^lbl_{ID}$")
    deployment_id: str = Field(pattern=rf"^dep_{ID}$")
    model_version_id: str = Field(pattern=rf"^mdl_{ID}$")
    plan_id: str = Field(pattern=rf"^pln_{ID}$")
    preparation_run_id: str = Field(pattern=rf"^run_{ID}$")
    package_manifest_sha256: str = Field(pattern=SHA256)
    prediction_manifest_sha256: str = Field(pattern=SHA256)
    label_manifest_sha256: str = Field(pattern=SHA256)
    label_batch_ids: list[str] = Field(default_factory=list, max_length=50_000)
    label_manifest_sha256s: list[str] = Field(
        default_factory=list,
        max_length=50_000,
    )
    prepared_manifest_sha256: str = Field(pattern=SHA256)
    candidate_manifest_sha256: str = Field(pattern=SHA256)
    reference_partition: Literal["test"] = "test"
    reference_row_count: int = Field(gt=0, le=50_000)
    current_row_count: int = Field(gt=0, le=50_000)
    labeled_row_count: int = Field(gt=1, le=50_000)
    label_coverage: float = Field(gt=0, le=1)
    input_drift: InputDriftSummary
    prediction_drift: PredictionDriftSummary
    performance: PerformanceSummary
    engine: Literal["evidently"] = "evidently"
    engine_version: str = Field(min_length=1, max_length=80)
    engine_snapshot: MonitoringArtifact
    manifest_uri: str = Field(min_length=1, max_length=1000)
    created_at: datetime
    created_by: str = Field(pattern=rf"^svc_{ID}$")
    requested_by: str = Field(pattern=rf"^(usr|svc)_{ID}$")
    correlation_id: str = Field(min_length=1, max_length=120)
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9._:-]{16,200}$")
    raw_rows_logged: Literal[False] = False
    prediction_values_logged: Literal[False] = False
    label_values_logged: Literal[False] = False

    @model_validator(mode="after")
    def validate_manifest(self) -> Self:
        if self.created_at.tzinfo is None:
            raise ValueError("monitoring report timestamp must be timezone-aware")
        if self.labeled_row_count > self.current_row_count or abs(
            self.label_coverage - self.labeled_row_count / self.current_row_count
        ) > 1e-12:
            raise ValueError("monitoring label coverage does not match row counts")
        if self.performance.row_count != self.labeled_row_count:
            raise ValueError("performance rows do not match labeled rows")
        if self.schema_version == "1.0.0":
            if self.label_batch_ids or self.label_manifest_sha256s:
                raise ValueError("legacy monitoring reports cannot contain label chains")
        elif (
            not self.label_batch_ids
            or len(self.label_batch_ids) != len(self.label_manifest_sha256s)
            or any(
                re.fullmatch(rf"lbl_{ID}", item) is None
                for item in self.label_batch_ids
            )
            or any(
                re.fullmatch(r"[0-9a-f]{64}", item) is None
                for item in self.label_manifest_sha256s
            )
            or self.label_batch_ids[-1] != self.label_batch_id
            or self.label_manifest_sha256s[-1] != self.label_manifest_sha256
        ):
            raise ValueError("monitoring label chain is inconsistent")
        prefix = monitoring_artifact_prefix(
            self.organization_id,
            self.project_id,
            self.deployment_id,
        )
        expected = f"{prefix}reports/{self.monitoring_report_id}/"
        if (
            self.engine_snapshot.uri != f"{expected}evidently.json"
            or self.engine_snapshot.media_type != "application/json"
            or self.manifest_uri != f"{expected}manifest.json"
        ):
            raise ValueError("monitoring report artifacts must use the canonical path")
        return self

    @model_serializer(mode="wrap")
    def serialize_versioned(self, handler):
        data = handler(self)
        if self.schema_version == "1.0.0":
            data.pop("label_batch_ids", None)
            data.pop("label_manifest_sha256s", None)
        return data


def monitoring_artifact_prefix(
    organization_id: str,
    project_id: str,
    deployment_id: str,
) -> str:
    return (
        f"nunmai://tenants/{organization_id}/projects/{project_id}/"
        f"monitoring/{deployment_id}/"
    )
