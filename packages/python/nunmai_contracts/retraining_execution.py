"""Authorized retraining and shared-window incumbent/challenger evidence."""

from datetime import datetime
from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from nunmai_contracts.candidate import (
    CandidateFeatureImportance,
    CandidateResourceBudget,
    CandidateResourceUsage,
)
from nunmai_contracts.governance import ActorRole, contract_fingerprint
from nunmai_contracts.retraining_review import (
    RetrainingCandidateComparisonRequirements,
)
from nunmai_contracts.source_snapshot import ID, SHA256


class StrictModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        allow_inf_nan=False,
    )


class RetrainingExecutionRequest(StrictModel):
    """Explicit human authorization fields; trusted context supplies identity."""

    schema_version: Literal["1.0.0"] = "1.0.0"
    actor_roles: list[ActorRole] = Field(min_length=1, max_length=10)
    rationale: str = Field(min_length=12, max_length=1000)

    @model_validator(mode="after")
    def validate_roles(self) -> Self:
        if (
            len(set(self.actor_roles)) != len(self.actor_roles)
            or ActorRole.OPERATIONS_APPROVER not in self.actor_roles
        ):
            raise ValueError("retraining execution requires an operations approver")
        return self


class RetrainingExecutionAuthorization(StrictModel):
    """One bounded authority to train and compare, with no lifecycle authority."""

    schema_version: Literal["1.0.0"] = "1.0.0"
    authorization_id: str = Field(pattern=rf"^rta_{ID}$")
    execution_run_id: str = Field(pattern=rf"^run_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    proposal_id: str = Field(pattern=rf"^rtp_{ID}$")
    proposal_sha256: str = Field(pattern=SHA256)
    comparison_plan_id: str = Field(pattern=rf"^rcp_{ID}$")
    comparison_requirements_sha256: str = Field(pattern=SHA256)
    approval_id: str = Field(pattern=rf"^apr_{ID}$")
    approval_request_sha256: str = Field(pattern=SHA256)
    approval_decision_ids: list[str] = Field(min_length=1, max_length=10)
    approval_decision_sha256s: list[str] = Field(min_length=1, max_length=10)
    plan_id: str = Field(pattern=rf"^pln_{ID}$")
    plan_sha256: str = Field(pattern=SHA256)
    preparation_run_id: str = Field(pattern=rf"^run_{ID}$")
    prepared_manifest_sha256: str = Field(pattern=SHA256)
    comparison_window_id: str = Field(pattern=rf"^mon_{ID}$")
    comparison_window_sha256: str = Field(pattern=SHA256)
    prediction_batch_job_id: str = Field(pattern=rf"^run_{ID}$")
    prediction_manifest_sha256: str = Field(pattern=SHA256)
    incumbent_deployment_id: str = Field(pattern=rf"^dep_{ID}$")
    incumbent_model_version_id: str = Field(pattern=rf"^mdl_{ID}$")
    incumbent_package_sha256: str = Field(pattern=SHA256)
    label_batch_ids: list[str] = Field(min_length=1, max_length=50_000)
    label_manifest_sha256s: list[str] = Field(min_length=1, max_length=50_000)
    training_data_policy: Literal["approved_preparation_replay"] = (
        "approved_preparation_replay"
    )
    requested_by: str = Field(pattern=rf"^usr_{ID}$")
    actor_roles: list[ActorRole] = Field(min_length=1, max_length=10)
    rationale: str = Field(min_length=12, max_length=1000)
    requested_at: datetime
    correlation_id: str = Field(min_length=1, max_length=120)
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9._:-]{16,200}$")
    training_authorized: Literal[True] = True
    comparison_authorized: Literal[True] = True
    candidate_acceptance_authorized: Literal[False] = False
    promotion_authorized: Literal[False] = False
    traffic_authorized: Literal[False] = False
    automatic_execution: Literal[False] = False

    @model_validator(mode="after")
    def validate_authorization(self) -> Self:
        if self.requested_at.tzinfo is None:
            raise ValueError("retraining authorization timestamp must be timezone-aware")
        if (
            len(set(self.actor_roles)) != len(self.actor_roles)
            or ActorRole.OPERATIONS_APPROVER not in self.actor_roles
        ):
            raise ValueError("retraining authorization requires operations authority")
        if (
            len(self.approval_decision_ids) != len(self.approval_decision_sha256s)
            or len(set(self.approval_decision_ids)) != len(self.approval_decision_ids)
            or any(
                not item.startswith("apd_") or len(item) != 40
                for item in self.approval_decision_ids
            )
            or len(self.label_batch_ids) != len(self.label_manifest_sha256s)
            or len(set(self.label_batch_ids)) != len(self.label_batch_ids)
        ):
            raise ValueError("retraining authorization evidence lists are inconsistent")
        return self


class SharedWindowModelMetrics(StrictModel):
    row_count: int = Field(gt=1, le=50_000)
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
        if (
            self.positive_count + self.negative_count != self.row_count
            or self.true_positive
            + self.false_positive
            + self.true_negative
            + self.false_negative
            != self.row_count
            or self.true_positive + self.false_negative != self.positive_count
            or self.true_negative + self.false_positive != self.negative_count
        ):
            raise ValueError("shared-window metric counts are inconsistent")
        return self


class RetrainingComparisonArtifact(StrictModel):
    uri: str = Field(min_length=1, max_length=1000)
    media_type: Literal[
        "application/zip",
        "application/vnd.apache.parquet",
    ]
    byte_size: int = Field(gt=0)
    sha256: str = Field(pattern=SHA256)


class RetrainingComparisonOutcome(StrEnum):
    COMPARISON_PASSED = "comparison_passed"
    NO_GO = "no_go"


class RetrainingCandidateComparisonManifest(StrictModel):
    """A completed comparison is evidence, never acceptance or promotion."""

    schema_version: Literal["1.0.0"] = "1.0.0"
    comparison_id: str = Field(pattern=rf"^rtc_{ID}$")
    challenger_id: str = Field(pattern=rf"^chl_{ID}$")
    execution_run_id: str = Field(pattern=rf"^run_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    proposal_id: str = Field(pattern=rf"^rtp_{ID}$")
    authorization: RetrainingExecutionAuthorization
    authorization_sha256: str = Field(pattern=SHA256)
    requirements: RetrainingCandidateComparisonRequirements
    requirements_sha256: str = Field(pattern=SHA256)
    plan_id: str = Field(pattern=rf"^pln_{ID}$")
    plan_sha256: str = Field(pattern=SHA256)
    preparation_run_id: str = Field(pattern=rf"^run_{ID}$")
    prepared_manifest_sha256: str = Field(pattern=SHA256)
    comparison_window_id: str = Field(pattern=rf"^mon_{ID}$")
    comparison_window_sha256: str = Field(pattern=SHA256)
    prediction_manifest_sha256: str = Field(pattern=SHA256)
    incumbent_deployment_id: str = Field(pattern=rf"^dep_{ID}$")
    incumbent_model_version_id: str = Field(pattern=rf"^mdl_{ID}$")
    incumbent_package_sha256: str = Field(pattern=SHA256)
    training_data_policy: Literal["approved_preparation_replay"] = (
        "approved_preparation_replay"
    )
    monitoring_window_used_for_training: Literal[False] = False
    monitoring_window_used_for_selection: Literal[False] = False
    engine: Literal["autogluon_tabular"] = "autogluon_tabular"
    engine_version: str = Field(min_length=1, max_length=80)
    selected_model_name: str = Field(min_length=1, max_length=300)
    selected_model_type: str = Field(min_length=1, max_length=200)
    random_seed: int = Field(ge=0, le=2**32 - 1)
    resource_budget: CandidateResourceBudget
    resource_usage: CandidateResourceUsage
    selected_threshold: float = Field(ge=0, le=1)
    threshold_selected_on: Literal["validation"] = "validation"
    feature_importance: list[CandidateFeatureImportance] = Field(min_length=1)
    incumbent_metrics: SharedWindowModelMetrics
    challenger_metrics: SharedWindowModelMetrics
    primary_metric: Literal["roc_auc"] = "roc_auc"
    absolute_improvement: float = Field(ge=-1, le=1)
    required_materiality_threshold: float = Field(ge=0, le=1)
    primary_metric_passed: bool
    calibration_passed: bool
    latency_passed: bool
    explanation_passed: bool
    outcome: RetrainingComparisonOutcome
    outcome_reasons: list[str] = Field(min_length=1, max_length=20)
    challenger_model_artifact: RetrainingComparisonArtifact
    shared_window_artifact: RetrainingComparisonArtifact
    manifest_uri: str = Field(min_length=1, max_length=1000)
    training_executed: Literal[True] = True
    comparison_executed: Literal[True] = True
    candidate_acceptance_required: Literal[True] = True
    candidate_acceptance_authorized: Literal[False] = False
    promotion_authorized: Literal[False] = False
    traffic_authorized: Literal[False] = False
    automatic_execution: Literal[False] = False
    authorized_at: datetime
    created_at: datetime
    created_by: str = Field(pattern=rf"^svc_{ID}$")
    raw_rows_logged: Literal[False] = False

    @model_validator(mode="after")
    def validate_manifest(self) -> Self:
        authorization = self.authorization
        requirements = self.requirements
        if (
            self.authorized_at.tzinfo is None
            or self.created_at.tzinfo is None
            or self.created_at < self.authorized_at
        ):
            raise ValueError("retraining comparison timestamps are invalid")
        if (
            self.authorization_sha256 != contract_fingerprint(authorization)
            or self.requirements_sha256 != contract_fingerprint(requirements)
            or self.execution_run_id != authorization.execution_run_id
            or self.organization_id != authorization.organization_id
            or self.project_id != authorization.project_id
            or self.proposal_id != authorization.proposal_id
            or self.proposal_id != requirements.proposal_id
            or authorization.comparison_plan_id != requirements.comparison_plan_id
            or authorization.comparison_requirements_sha256
            != self.requirements_sha256
            or self.plan_id != authorization.plan_id
            or self.plan_id != requirements.plan_id
            or self.plan_sha256 != authorization.plan_sha256
            or self.plan_sha256 != requirements.plan_sha256
            or self.preparation_run_id != authorization.preparation_run_id
            or self.prepared_manifest_sha256
            != authorization.prepared_manifest_sha256
            or self.comparison_window_id != authorization.comparison_window_id
            or self.comparison_window_id != requirements.comparison_window_id
            or self.comparison_window_sha256
            != authorization.comparison_window_sha256
            or self.comparison_window_sha256
            != requirements.comparison_window_sha256
            or self.prediction_manifest_sha256
            != authorization.prediction_manifest_sha256
            or self.incumbent_deployment_id
            != authorization.incumbent_deployment_id
            or self.incumbent_deployment_id
            != requirements.incumbent_deployment_id
            or self.incumbent_model_version_id
            != authorization.incumbent_model_version_id
            or self.incumbent_model_version_id
            != requirements.incumbent_model_version_id
            or self.incumbent_package_sha256
            != authorization.incumbent_package_sha256
        ):
            raise ValueError("retraining comparison lineage is inconsistent")
        if (
            self.incumbent_metrics.row_count != self.challenger_metrics.row_count
            or self.incumbent_metrics.row_count
            < requirements.minimum_labeled_row_count
        ):
            raise ValueError("models were not compared on the required shared window")
        expected_improvement = (
            self.challenger_metrics.roc_auc - self.incumbent_metrics.roc_auc
        )
        if (
            abs(self.absolute_improvement - expected_improvement) > 1e-12
            or self.required_materiality_threshold
            != requirements.required_materiality_threshold
            or self.primary_metric_passed
            != (expected_improvement >= self.required_materiality_threshold)
            or self.calibration_passed
            != (
                self.challenger_metrics.brier_score
                <= self.incumbent_metrics.brier_score
            )
            or self.latency_passed
            != (
                self.resource_usage.validation_inference_latency_ms_per_row
                <= requirements.maximum_inference_latency_ms
            )
            or self.explanation_passed != bool(self.feature_importance)
        ):
            raise ValueError("retraining comparison gates are not derived")
        passed = (
            (
                not requirements.requires_baseline_improvement
                or self.primary_metric_passed
            )
            and self.latency_passed
            and (not requirements.requires_calibration or self.calibration_passed)
            and (not requirements.requires_explanations or self.explanation_passed)
            and self.resource_usage.budget_adhered
        )
        if self.outcome != (
            RetrainingComparisonOutcome.COMPARISON_PASSED
            if passed
            else RetrainingComparisonOutcome.NO_GO
        ):
            raise ValueError("retraining comparison outcome is inconsistent")
        prefix = retraining_comparison_artifact_prefix(
            self.organization_id,
            self.project_id,
            self.proposal_id,
            self.comparison_id,
        )
        if (
            self.challenger_model_artifact.uri != f"{prefix}challenger-model.zip"
            or self.challenger_model_artifact.media_type != "application/zip"
            or self.shared_window_artifact.uri != f"{prefix}shared-window.parquet"
            or self.shared_window_artifact.media_type
            != "application/vnd.apache.parquet"
            or self.manifest_uri != f"{prefix}manifest.json"
        ):
            raise ValueError("retraining comparison artifact path is not canonical")
        return self


def retraining_comparison_artifact_prefix(
    organization_id: str,
    project_id: str,
    proposal_id: str,
    comparison_id: str,
) -> str:
    return (
        f"nunmai://tenants/{organization_id}/projects/{project_id}/"
        f"retraining/{proposal_id}/comparisons/{comparison_id}/"
    )
