"""Review and candidate-comparison requirements for retraining proposals."""

from datetime import datetime
from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from nunmai_contracts.governance import (
    ActorRole,
    ApprovalDecision,
    ApprovalDecisionKind,
    ApprovalEvaluation,
    ApprovalStatus,
    contract_fingerprint,
    evaluate_approval,
)
from nunmai_contracts.monitoring import MonitoringReportManifest
from nunmai_contracts.monitoring_alert import MonitoringAlertEvaluationManifest
from nunmai_contracts.pipeline_plan import PipelinePlan
from nunmai_contracts.source_snapshot import ID, SHA256


class StrictModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        allow_inf_nan=False,
    )


class RetrainingProposalDecisionRequest(StrictModel):
    """Reviewer fields only; trusted request context supplies identity and time."""

    schema_version: Literal["1.0.0"] = "1.0.0"
    decision: ApprovalDecisionKind
    actor_roles: list[ActorRole] = Field(min_length=1, max_length=10)
    rationale: str = Field(min_length=10, max_length=1000)

    @model_validator(mode="after")
    def validate_roles(self) -> Self:
        if len(set(self.actor_roles)) != len(self.actor_roles):
            raise ValueError("actor_roles must be unique")
        return self


class RetrainingReviewDisposition(StrEnum):
    PENDING_REVIEW = "pending_review"
    CANDIDATE_COMPARISON_REQUESTED = "candidate_comparison_requested"
    REJECTED = "rejected"
    EXPIRED = "expired"


class RetrainingCandidateComparisonRequirements(StrictModel):
    """Frozen shared-window requirements; this is not a training command."""

    schema_version: Literal["1.0.0"] = "1.0.0"
    comparison_plan_id: str = Field(pattern=rf"^rcp_{ID}$")
    proposal_id: str = Field(pattern=rf"^rtp_{ID}$")
    proposal_sha256: str = Field(pattern=SHA256)
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    plan_id: str = Field(pattern=rf"^pln_{ID}$")
    plan_sha256: str = Field(pattern=SHA256)
    objective_sha256: str = Field(pattern=SHA256)
    comparison_window_id: str = Field(pattern=rf"^mon_{ID}$")
    comparison_window_sha256: str = Field(pattern=SHA256)
    incumbent_deployment_id: str = Field(pattern=rf"^dep_{ID}$")
    incumbent_model_version_id: str = Field(pattern=rf"^mdl_{ID}$")
    primary_metric: str = Field(min_length=1, max_length=80)
    required_metrics: list[str] = Field(min_length=1, max_length=20)
    required_materiality_threshold: float = Field(ge=0, le=10)
    minimum_labeled_row_count: int = Field(gt=1, le=50_000)
    minimum_label_coverage: float = Field(gt=0, le=1)
    maximum_inference_latency_ms: int = Field(gt=0)
    requires_shared_evaluation_window: Literal[True] = True
    requires_same_objective: Literal[True] = True
    requires_baseline_improvement: bool
    requires_calibration: bool
    requires_explanations: bool
    requires_candidate_acceptance: Literal[True] = True
    requires_production_promotion: Literal[True] = True
    training_authorized: Literal[False] = False
    candidate_acceptance_authorized: Literal[False] = False
    promotion_authorized: Literal[False] = False
    traffic_authorized: Literal[False] = False
    automatic_execution: Literal[False] = False
    created_at: datetime
    created_by: str = Field(pattern=rf"^svc_{ID}$")

    @model_validator(mode="after")
    def validate_requirements(self) -> Self:
        if self.created_at.tzinfo is None:
            raise ValueError("comparison requirements timestamp must be timezone-aware")
        if (
            self.required_metrics[0] != self.primary_metric
            or len(set(self.required_metrics)) != len(self.required_metrics)
        ):
            raise ValueError("comparison metrics must be unique and primary-first")
        return self


class RetrainingProposalReview(StrictModel):
    """Freshly derived proposal review with no execution authority."""

    schema_version: Literal["1.0.0"] = "1.0.0"
    alert_evaluation: MonitoringAlertEvaluationManifest
    decisions: list[ApprovalDecision] = Field(default_factory=list)
    approval_evaluation: ApprovalEvaluation
    disposition: RetrainingReviewDisposition
    candidate_comparison_requested: bool
    comparison_requirements_sha256: str = Field(pattern=SHA256)
    comparison_requirements: RetrainingCandidateComparisonRequirements
    training_authorized: Literal[False] = False
    candidate_acceptance_authorized: Literal[False] = False
    promotion_authorized: Literal[False] = False
    traffic_authorized: Literal[False] = False
    automatic_execution: Literal[False] = False

    @model_validator(mode="after")
    def validate_review(self) -> Self:
        proposal = self.alert_evaluation.retraining_proposal
        if proposal is None:
            raise ValueError("retraining review requires proposal evidence")
        expected_evaluation = evaluate_approval(
            proposal.approval_request,
            self.decisions,
            self.approval_evaluation.evaluated_at,
        )
        if self.approval_evaluation != expected_evaluation:
            raise ValueError("retraining approval evaluation is not derived")
        dispositions = {
            ApprovalStatus.PENDING: RetrainingReviewDisposition.PENDING_REVIEW,
            ApprovalStatus.APPROVED: (
                RetrainingReviewDisposition.CANDIDATE_COMPARISON_REQUESTED
            ),
            ApprovalStatus.REJECTED: RetrainingReviewDisposition.REJECTED,
            ApprovalStatus.EXPIRED: RetrainingReviewDisposition.EXPIRED,
        }
        expected_disposition = dispositions[self.approval_evaluation.status]
        if (
            self.disposition != expected_disposition
            or self.candidate_comparison_requested
            != (self.approval_evaluation.status == ApprovalStatus.APPROVED)
        ):
            raise ValueError("retraining review disposition is invalid")
        requirements = self.comparison_requirements
        if (
            requirements.proposal_id != proposal.proposal_id
            or requirements.proposal_sha256 != contract_fingerprint(proposal)
            or requirements.organization_id != proposal.organization_id
            or requirements.project_id != proposal.project_id
            or requirements.plan_id != proposal.plan_id
            or requirements.plan_sha256 != proposal.plan_sha256
            or requirements.comparison_window_id != proposal.monitoring_report_id
            or requirements.comparison_window_sha256
            != proposal.monitoring_report_sha256
            or requirements.incumbent_deployment_id != proposal.deployment_id
            or requirements.incumbent_model_version_id != proposal.model_version_id
            or self.comparison_requirements_sha256
            != contract_fingerprint(requirements)
        ):
            raise ValueError("candidate comparison requirements do not match proposal")
        return self


def build_retraining_proposal_review(
    *,
    alert_evaluation: MonitoringAlertEvaluationManifest,
    monitoring_report: MonitoringReportManifest,
    plan: PipelinePlan,
    decisions: list[ApprovalDecision],
    evaluated_at: datetime,
) -> RetrainingProposalReview:
    proposal = alert_evaluation.retraining_proposal
    if proposal is None:
        raise ValueError("alert evaluation has no retraining proposal")
    if (
        plan.plan_id != proposal.plan_id
        or plan.organization_id != proposal.organization_id
        or plan.project_id != proposal.project_id
        or contract_fingerprint(plan) != proposal.plan_sha256
        or monitoring_report.monitoring_report_id != proposal.monitoring_report_id
        or contract_fingerprint(monitoring_report)
        != proposal.monitoring_report_sha256
    ):
        raise ValueError("comparison plan lineage does not match proposal")
    metrics = [plan.training.primary_metric]
    metrics.extend(
        item for item in plan.training.secondary_metrics if item not in metrics
    )
    requirements = RetrainingCandidateComparisonRequirements(
        comparison_plan_id=(
            "rcp_" + proposal.proposal_id.removeprefix("rtp_")
        ),
        proposal_id=proposal.proposal_id,
        proposal_sha256=contract_fingerprint(proposal),
        organization_id=proposal.organization_id,
        project_id=proposal.project_id,
        plan_id=proposal.plan_id,
        plan_sha256=proposal.plan_sha256,
        objective_sha256=contract_fingerprint(plan.objective),
        comparison_window_id=proposal.monitoring_report_id,
        comparison_window_sha256=proposal.monitoring_report_sha256,
        incumbent_deployment_id=proposal.deployment_id,
        incumbent_model_version_id=proposal.model_version_id,
        primary_metric=plan.training.primary_metric,
        required_metrics=metrics,
        required_materiality_threshold=plan.training.materiality_threshold,
        minimum_labeled_row_count=monitoring_report.labeled_row_count,
        minimum_label_coverage=monitoring_report.label_coverage,
        maximum_inference_latency_ms=plan.evaluation.max_inference_latency_ms,
        requires_baseline_improvement=plan.evaluation.require_baseline_improvement,
        requires_calibration=plan.evaluation.require_calibration,
        requires_explanations=plan.evaluation.require_explanations,
        created_at=proposal.created_at,
        created_by=proposal.created_by,
    )
    approval = evaluate_approval(
        proposal.approval_request,
        decisions,
        evaluated_at,
    )
    dispositions = {
        ApprovalStatus.PENDING: RetrainingReviewDisposition.PENDING_REVIEW,
        ApprovalStatus.APPROVED: (
            RetrainingReviewDisposition.CANDIDATE_COMPARISON_REQUESTED
        ),
        ApprovalStatus.REJECTED: RetrainingReviewDisposition.REJECTED,
        ApprovalStatus.EXPIRED: RetrainingReviewDisposition.EXPIRED,
    }
    return RetrainingProposalReview(
        alert_evaluation=alert_evaluation,
        decisions=decisions,
        approval_evaluation=approval,
        disposition=dispositions[approval.status],
        candidate_comparison_requested=(approval.status == ApprovalStatus.APPROVED),
        comparison_requirements_sha256=contract_fingerprint(requirements),
        comparison_requirements=requirements,
    )
