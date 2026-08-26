"""Version 1 of the governed Nunmai PipelinePlan contract."""

from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

NonEmptyName = Annotated[str, Field(min_length=1, max_length=200)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class TaskType(StrEnum):
    BINARY_CLASSIFICATION = "binary_classification"
    MULTICLASS_CLASSIFICATION = "multiclass_classification"
    REGRESSION = "regression"
    FORECASTING = "forecasting"


class SplitStrategy(StrEnum):
    STRATIFIED = "stratified"
    GROUP = "group"
    TIME = "time"
    ROLLING_ORIGIN = "rolling_origin"


class OperatorKind(StrEnum):
    PARSE = "parse"
    FILTER = "filter"
    DEDUPLICATE = "deduplicate"
    IMPUTE = "impute"
    ENCODE = "encode"
    JOIN = "join"
    DATE_PARTS = "date_parts"
    SCALE = "scale"


class Objective(StrictModel):
    task_type: TaskType
    entity_keys: list[NonEmptyName] = Field(min_length=1)
    target: NonEmptyName
    positive_class: str | int | bool | None = None
    as_of_column: NonEmptyName | None = None
    horizon: int | None = Field(default=None, gt=0)
    business_cost: dict[str, float] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_semantics(self) -> Self:
        if self.target in self.entity_keys:
            raise ValueError("target cannot also be an entity key")
        if self.task_type == TaskType.BINARY_CLASSIFICATION and self.positive_class is None:
            raise ValueError("binary classification requires positive_class")
        if self.task_type == TaskType.FORECASTING:
            if self.as_of_column is None or self.horizon is None:
                raise ValueError("forecasting requires as_of_column and horizon")
        elif self.horizon is not None:
            raise ValueError("horizon is reserved for forecasting")
        return self


class Snapshot(StrictModel):
    dataset_version_id: str = Field(pattern=r"^dsv_[0-9a-f-]{36}$")
    selected_assets: list[NonEmptyName] = Field(min_length=1)
    row_count: int = Field(ge=0)
    column_count: int = Field(gt=0)
    observation_start: str | None = None
    observation_end: str | None = None


class Split(StrictModel):
    strategy: SplitStrategy
    validation_fraction: float = Field(gt=0, lt=0.5)
    test_fraction: float = Field(gt=0, lt=0.5)
    grouping_keys: list[NonEmptyName] = Field(default_factory=list)
    random_seed: int = Field(ge=0, le=2**32 - 1)
    leakage_embargo_days: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def validate_fraction_total(self) -> Self:
        if self.validation_fraction + self.test_fraction >= 0.8:
            raise ValueError("validation and test fractions leave too little training data")
        if self.strategy == SplitStrategy.GROUP and not self.grouping_keys:
            raise ValueError("group split requires grouping_keys")
        return self


class PreparationOperator(StrictModel):
    step_id: str = Field(pattern=r"^step_[a-z0-9_]+$")
    kind: OperatorKind
    inputs: list[NonEmptyName] = Field(min_length=1)
    outputs: list[NonEmptyName] = Field(min_length=1)
    parameters: dict[str, str | int | float | bool | list[str]] = Field(default_factory=dict)
    reversible: bool
    expected_row_impact: Literal["none", "decrease", "increase", "unknown"]


class QualityExpectation(StrictModel):
    expectation: NonEmptyName
    columns: list[NonEmptyName] = Field(default_factory=list)
    severity: Literal["warning", "error"]
    failure_behavior: Literal["continue", "block"]
    parameters: dict[str, str | int | float | bool] = Field(default_factory=dict)


class FeatureDefinition(StrictModel):
    name: NonEmptyName
    source_columns: list[NonEmptyName] = Field(min_length=1)
    availability_column: NonEmptyName | None = None
    encoding: NonEmptyName | None = None
    point_in_time_safe: bool


class TrainingSpec(StrictModel):
    baseline: Literal["logistic", "median", "linear", "seasonal_naive"]
    candidate_families: list[NonEmptyName] = Field(min_length=1)
    time_budget_seconds: int = Field(gt=0, le=86_400)
    primary_metric: NonEmptyName
    secondary_metrics: list[NonEmptyName] = Field(default_factory=list)
    materiality_threshold: float = Field(ge=0)


class EvaluationSpec(StrictModel):
    segment_columns: list[NonEmptyName] = Field(default_factory=list)
    require_calibration: bool = False
    require_explanations: bool = True
    require_baseline_improvement: bool = True
    max_inference_latency_ms: int = Field(gt=0)


class DeploymentSpec(StrictModel):
    modes: list[Literal["batch", "online"]] = Field(min_length=1)
    canary_percentage: int = Field(default=10, ge=1, le=50)
    rollback_model_version_id: str | None = Field(
        default=None, pattern=r"^mdl_[0-9a-f-]{36}$"
    )


class MonitoringSpec(StrictModel):
    reference_window: NonEmptyName
    drift_metrics: list[NonEmptyName] = Field(min_length=1)
    label_join_keys: list[NonEmptyName] = Field(min_length=1)
    alert_thresholds: dict[str, float] = Field(default_factory=dict)
    retraining_policy: Literal["proposal_only", "pre_authorized"] = "proposal_only"

    @model_validator(mode="after")
    def validate_alert_thresholds(self) -> Self:
        allowed = {
            "psi",
            "dataset_drift_share",
            "prediction_positive_rate_delta",
            "roc_auc_drop",
            "pr_auc_drop",
            "brier_score_increase",
            "log_loss_increase",
            "accuracy_drop",
        }
        unknown = set(self.alert_thresholds).difference(allowed)
        if unknown:
            raise ValueError("monitoring alert threshold names are not supported")
        if any(value <= 0 or value > 10 for value in self.alert_thresholds.values()):
            raise ValueError("monitoring alert thresholds must be greater than 0 and at most 10")
        return self


class PipelinePlan(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    plan_id: str = Field(pattern=r"^pln_[0-9a-f-]{36}$")
    organization_id: str = Field(pattern=r"^org_[0-9a-f-]{36}$")
    project_id: str = Field(pattern=r"^prj_[0-9a-f-]{36}$")
    objective: Objective
    snapshot: Snapshot
    split: Split
    preparation: list[PreparationOperator] = Field(default_factory=list)
    quality: list[QualityExpectation] = Field(default_factory=list)
    features: list[FeatureDefinition] = Field(default_factory=list)
    training: TrainingSpec
    evaluation: EvaluationSpec
    deployment: DeploymentSpec
    monitoring: MonitoringSpec

    @model_validator(mode="after")
    def validate_temporal_policy(self) -> Self:
        temporal = self.objective.as_of_column is not None
        if temporal and self.split.strategy == SplitStrategy.STRATIFIED:
            raise ValueError("temporal objectives cannot use a stratified random split")
        if self.objective.task_type == TaskType.FORECASTING:
            if self.split.strategy != SplitStrategy.ROLLING_ORIGIN:
                raise ValueError("forecasting requires rolling_origin validation")
            if self.training.baseline != "seasonal_naive":
                raise ValueError("forecasting requires a seasonal_naive baseline")
        return self
