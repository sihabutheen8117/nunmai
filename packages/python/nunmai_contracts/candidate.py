"""Immutable evidence for one governed AutoGluon candidate finalization."""

from datetime import datetime
from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from nunmai_contracts.baseline import (
    BinaryClassificationMetrics,
    ExperimentTrackingBackend,
    experiment_artifact_prefix,
    model_artifact_prefix,
)
from nunmai_contracts.governance import (
    ApprovalKind,
    ApprovalRequest,
    ModelVersionState,
    contract_fingerprint,
)
from nunmai_contracts.prepared_dataset import PreparedPartitionKind
from nunmai_contracts.source_snapshot import ID, SHA256


class StrictModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        allow_inf_nan=False,
    )


class CandidateEngine(StrEnum):
    AUTOGLUON_TABULAR = "autogluon_tabular"


class CandidateRecommendation(StrEnum):
    NOMINATE = "nominate"
    NO_GO = "no_go"


class CandidateResourceBudget(StrictModel):
    time_limit_seconds: int = Field(gt=0, le=86_400)
    cpu_count: int = Field(gt=0, le=256)
    memory_limit_gb: float = Field(gt=0, le=4096)
    gpu_count: int = Field(ge=0, le=32)
    candidate_limit: int = Field(gt=0, le=100)
    max_estimated_cost_usd: float = Field(gt=0, le=1_000_000)
    cpu_hour_cost_usd: float = Field(ge=0, le=100_000)
    gpu_hour_cost_usd: float = Field(ge=0, le=100_000)
    fit_strategy: Literal["sequential"] = "sequential"
    memory_enforcement: Literal["autogluon_soft_limit"] = "autogluon_soft_limit"


class CandidateResourceUsage(StrictModel):
    training_duration_seconds: float = Field(ge=0)
    validation_inference_latency_ms_per_row: float = Field(ge=0)
    trained_model_count: int = Field(gt=0)
    estimated_cost_usd: float = Field(ge=0)
    cost_budget_adhered: bool
    budget_adhered: bool


class CandidateLeaderboardEntry(StrictModel):
    rank: int = Field(gt=0)
    model_name: str = Field(min_length=1, max_length=300)
    model_type: str = Field(min_length=1, max_length=200)
    validation_score: float = Field(ge=0, le=1)
    fit_time_seconds: float = Field(ge=0)
    validation_prediction_time_seconds: float = Field(ge=0)
    selected: bool


class CandidateFeatureImportance(StrictModel):
    feature: str = Field(min_length=1, max_length=200)
    importance: float


class BaselineComparison(StrictModel):
    partition: Literal[
        PreparedPartitionKind.VALIDATION,
        PreparedPartitionKind.TEST,
    ]
    metric: Literal["roc_auc"] = "roc_auc"
    baseline_value: float = Field(ge=0, le=1)
    candidate_value: float = Field(ge=0, le=1)
    absolute_improvement: float = Field(ge=-1, le=1)
    required_improvement: float = Field(ge=0, le=1)
    passed: bool

    @model_validator(mode="after")
    def validate_comparison(self) -> Self:
        expected = self.candidate_value - self.baseline_value
        if abs(self.absolute_improvement - expected) > 1e-12:
            raise ValueError("baseline comparison improvement is inconsistent")
        if self.passed != (self.absolute_improvement >= self.required_improvement):
            raise ValueError("baseline comparison gate is inconsistent")
        return self


class CandidateArtifact(StrictModel):
    uri: str = Field(min_length=1, max_length=1000)
    media_type: Literal[
        "application/zip",
        "application/json",
        "text/markdown",
    ]
    byte_size: int = Field(gt=0)
    sha256: str = Field(pattern=SHA256)


class CandidateExperimentManifest(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    experiment_id: str = Field(pattern=rf"^exp_{ID}$")
    training_run_id: str = Field(pattern=rf"^run_{ID}$")
    model_version_id: str = Field(pattern=rf"^mdl_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    plan_id: str = Field(pattern=rf"^pln_{ID}$")
    preparation_run_id: str = Field(pattern=rf"^run_{ID}$")
    baseline_experiment_id: str = Field(pattern=rf"^exp_{ID}$")
    baseline_model_version_id: str = Field(pattern=rf"^mdl_{ID}$")
    baseline_manifest_sha256: str = Field(pattern=SHA256)
    prepared_manifest_sha256: str = Field(pattern=SHA256)
    plan_sha256: str = Field(pattern=SHA256)
    partition_sha256s: dict[PreparedPartitionKind, str]
    engine: Literal[CandidateEngine.AUTOGLUON_TABULAR] = (
        CandidateEngine.AUTOGLUON_TABULAR
    )
    engine_version: str = Field(min_length=1, max_length=80)
    random_seed: int = Field(ge=0, le=2**32 - 1)
    reproducibility: Literal["seeded_best_effort"] = "seeded_best_effort"
    resource_budget: CandidateResourceBudget
    resource_usage: CandidateResourceUsage
    allowed_model_types: list[str] = Field(min_length=1, max_length=30)
    selected_model_name: str = Field(min_length=1, max_length=300)
    selected_model_type: str = Field(min_length=1, max_length=200)
    primary_metric: Literal["roc_auc"] = "roc_auc"
    leaderboard: list[CandidateLeaderboardEntry] = Field(min_length=1, max_length=100)
    selected_threshold: float = Field(ge=0, le=1)
    threshold_selected_on: Literal[PreparedPartitionKind.VALIDATION] = (
        PreparedPartitionKind.VALIDATION
    )
    metrics: list[BinaryClassificationMetrics] = Field(min_length=3, max_length=3)
    baseline_comparisons: list[BaselineComparison] = Field(min_length=2, max_length=2)
    test_evaluated_once: Literal[True] = True
    selection_used_test_data: Literal[False] = False
    explanation_method: Literal["autogluon_feature_importance"] = (
        "autogluon_feature_importance"
    )
    feature_importance: list[CandidateFeatureImportance] = Field(min_length=1)
    recommendation: CandidateRecommendation
    recommendation_reasons: list[str] = Field(min_length=1, max_length=20)
    model_state: Literal[
        ModelVersionState.REGISTERED,
        ModelVersionState.CANDIDATE,
    ]
    approval_request: ApprovalRequest | None = None
    approval_request_sha256: str | None = Field(default=None, pattern=SHA256)
    tracking_backend: ExperimentTrackingBackend = (
        ExperimentTrackingBackend.LOCAL_EVIDENCE
    )
    tracking_experiment_id: str | None = Field(default=None, min_length=1, max_length=128)
    tracking_run_id: str | None = Field(default=None, min_length=1, max_length=128)
    model_artifact: CandidateArtifact
    signature_artifact: CandidateArtifact
    metrics_artifact: CandidateArtifact
    leaderboard_artifact: CandidateArtifact
    explanation_artifact: CandidateArtifact
    model_card_artifact: CandidateArtifact
    manifest_uri: str = Field(min_length=1, max_length=1000)
    code_image_digest: str = Field(pattern=rf"^sha256:[0-9a-f]{{64}}$")
    authorized_at: datetime
    created_at: datetime
    created_by: str = Field(pattern=rf"^(usr|svc)_{ID}$")

    @model_validator(mode="after")
    def validate_manifest(self) -> Self:
        if self.authorized_at.tzinfo is None or self.created_at.tzinfo is None:
            raise ValueError("candidate timestamps must be timezone-aware")
        if self.created_at < self.authorized_at:
            raise ValueError("candidate creation cannot precede authorization")
        if set(self.partition_sha256s) != set(PreparedPartitionKind):
            raise ValueError("candidate must bind all prepared partitions")
        metric_partitions = [item.partition for item in self.metrics]
        if set(metric_partitions) != set(PreparedPartitionKind) or len(set(metric_partitions)) != 3:
            raise ValueError("candidate requires one metric set per partition")
        if any(item.threshold != self.selected_threshold for item in self.metrics):
            raise ValueError("all candidate metrics must use the validation threshold")
        comparison_partitions = [item.partition for item in self.baseline_comparisons]
        if set(comparison_partitions) != {
            PreparedPartitionKind.VALIDATION,
            PreparedPartitionKind.TEST,
        } or len(set(comparison_partitions)) != 2:
            raise ValueError("candidate requires validation and test baseline comparisons")
        selected = [item for item in self.leaderboard if item.selected]
        if len(selected) != 1 or selected[0].model_name != self.selected_model_name:
            raise ValueError("leaderboard must identify exactly one selected model")
        if self.recommendation == CandidateRecommendation.NOMINATE:
            if (
                self.model_state != ModelVersionState.CANDIDATE
                or self.approval_request is None
                or self.approval_request_sha256 is None
            ):
                raise ValueError("nominated candidates require pending acceptance evidence")
            if (
                self.approval_request.kind != ApprovalKind.CANDIDATE_ACCEPTANCE
                or self.approval_request.organization_id != self.organization_id
                or self.approval_request.project_id != self.project_id
                or self.approval_request.subject.resource_id != self.model_version_id
                or self.approval_request_sha256
                != contract_fingerprint(self.approval_request)
            ):
                raise ValueError("candidate acceptance request is not bound to the model")
        elif (
            self.model_state != ModelVersionState.REGISTERED
            or self.approval_request is not None
            or self.approval_request_sha256 is not None
        ):
            raise ValueError("no-go candidates remain registered without an approval")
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
        expected = {
            self.manifest_uri: f"{experiment_prefix}manifest.json",
            self.metrics_artifact.uri: f"{experiment_prefix}metrics.json",
            self.leaderboard_artifact.uri: f"{experiment_prefix}leaderboard.json",
            self.explanation_artifact.uri: f"{experiment_prefix}explanations.json",
            self.model_card_artifact.uri: f"{experiment_prefix}model-card.md",
            self.model_artifact.uri: f"{model_prefix}model.zip",
            self.signature_artifact.uri: f"{model_prefix}signature.json",
        }
        if any(actual != canonical for actual, canonical in expected.items()):
            raise ValueError("candidate evidence artifact URI is not canonical")
        expected_media = {
            self.model_artifact.uri: "application/zip",
            self.signature_artifact.uri: "application/json",
            self.metrics_artifact.uri: "application/json",
            self.leaderboard_artifact.uri: "application/json",
            self.explanation_artifact.uri: "application/json",
            self.model_card_artifact.uri: "text/markdown",
        }
        artifacts = (
            self.model_artifact,
            self.signature_artifact,
            self.metrics_artifact,
            self.leaderboard_artifact,
            self.explanation_artifact,
            self.model_card_artifact,
        )
        if any(item.media_type != expected_media[item.uri] for item in artifacts):
            raise ValueError("candidate artifact media type is invalid")
        return self
