"""Contracts for an approval-gated binary-classification design proposal."""

from datetime import datetime
from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from nunmai_contracts.governance import (
    ActorRole,
    ApprovalDecision,
    ApprovalDecisionKind,
    ApprovalEvaluation,
    ApprovalKind,
    ApprovalRequest,
    ApprovalStatus,
    evaluate_approval,
)
from nunmai_contracts.pipeline_plan import PipelinePlan, TaskType
from nunmai_contracts.source_snapshot import ID, SHA256, contract_fingerprint


class StrictModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        allow_inf_nan=False,
    )


class FeatureAvailability(StrEnum):
    AT_PREDICTION = "at_prediction"
    POST_OUTCOME = "post_outcome"
    UNKNOWN = "unknown"


class ColumnAvailabilityDeclaration(StrictModel):
    column_name: str = Field(min_length=1, max_length=200)
    availability: FeatureAvailability


class PredictionDesignRequest(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    dataset_version_id: str = Field(pattern=rf"^dsv_{ID}$")
    target: str = Field(min_length=1, max_length=200)
    positive_class: str | int | bool
    entity_keys: list[str] = Field(min_length=1, max_length=10)
    as_of_column: str | None = Field(default=None, min_length=1, max_length=200)
    column_availability: list[ColumnAvailabilityDeclaration] = Field(
        default_factory=list
    )
    explicit_exclusions: list[str] = Field(default_factory=list, max_length=500)
    primary_metric: Literal["roc_auc", "pr_auc"] = "roc_auc"
    business_cost: dict[str, float] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_request(self) -> Self:
        if self.target in self.entity_keys:
            raise ValueError("target cannot also be an entity key")
        if self.as_of_column in self.entity_keys or self.as_of_column == self.target:
            raise ValueError("as_of_column must differ from target and entity keys")
        if len(set(self.entity_keys)) != len(self.entity_keys):
            raise ValueError("entity_keys must be unique")
        availability_names = [item.column_name for item in self.column_availability]
        if len(set(availability_names)) != len(availability_names):
            raise ValueError("column availability declarations must be unique")
        if len(set(self.explicit_exclusions)) != len(self.explicit_exclusions):
            raise ValueError("explicit_exclusions must be unique")
        reserved = {self.target, *self.entity_keys}
        if self.as_of_column is not None:
            reserved.add(self.as_of_column)
        if reserved.intersection(self.explicit_exclusions):
            raise ValueError("target/entity/as-of columns cannot be explicitly excluded")
        if reserved.intersection(availability_names):
            raise ValueError(
                "target/entity/as-of columns do not require feature availability"
            )
        if set(self.explicit_exclusions).intersection(availability_names):
            raise ValueError(
                "explicitly excluded columns cannot also declare feature availability"
            )
        if any(not key or len(key) > 80 for key in self.business_cost):
            raise ValueError("business cost names must contain 1 to 80 characters")
        if any(value < 0 for value in self.business_cost.values()):
            raise ValueError("business costs cannot be negative")
        return self


class ColumnDecisionKind(StrEnum):
    TARGET = "target"
    ENTITY_KEY = "entity_key"
    AS_OF = "as_of"
    FEATURE = "feature"
    EXCLUDED_USER = "excluded_user"
    EXCLUDED_POST_OUTCOME = "excluded_post_outcome"
    EXCLUDED_LEAKAGE_RISK = "excluded_leakage_risk"
    EXCLUDED_PROFILE_POLICY = "excluded_profile_policy"


class ColumnDecisionReason(StrEnum):
    USER_SELECTED_TARGET = "user_selected_target"
    USER_SELECTED_ENTITY = "user_selected_entity"
    USER_SELECTED_AS_OF = "user_selected_as_of"
    CONFIRMED_AT_PREDICTION = "confirmed_at_prediction"
    USER_EXCLUDED = "user_excluded"
    DECLARED_POST_OUTCOME = "declared_post_outcome"
    SUSPICIOUS_POST_OUTCOME_NAME = "suspicious_post_outcome_name"
    CONSTANT = "constant"
    EXCESSIVE_MISSINGNESS = "excessive_missingness"
    POTENTIAL_IDENTIFIER = "potential_identifier"
    UNSUPPORTED_TYPE = "unsupported_type"


class ColumnDecision(StrictModel):
    column_name: str = Field(min_length=1, max_length=200)
    decision: ColumnDecisionKind
    reason: ColumnDecisionReason
    point_in_time_safe: bool


class PredictionDesignProposal(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    dataset_version_id: str = Field(pattern=rf"^dsv_{ID}$")
    profile_id: str = Field(pattern=rf"^pro_{ID}$")
    request_fingerprint: str = Field(pattern=SHA256)
    profile_sha256: str = Field(pattern=SHA256)
    plan_sha256: str = Field(pattern=SHA256)
    approval_request_sha256: str = Field(pattern=SHA256)
    decisions: list[ColumnDecision] = Field(min_length=1)
    plan: PipelinePlan
    approval_request: ApprovalRequest

    @model_validator(mode="after")
    def validate_proposal(self) -> Self:
        if (
            self.plan.organization_id != self.organization_id
            or self.plan.project_id != self.project_id
            or self.plan.snapshot.dataset_version_id != self.dataset_version_id
        ):
            raise ValueError("proposal and plan scope must match")
        if self.plan.objective.task_type != TaskType.BINARY_CLASSIFICATION:
            raise ValueError("prediction design v1 supports binary classification only")
        if self.approval_request.kind != ApprovalKind.PREDICTION_DESIGN:
            raise ValueError("proposal requires a prediction-design approval")
        if self.approval_request.subject.resource_id != self.plan.plan_id:
            raise ValueError("approval subject must be the proposed plan")
        if (
            self.approval_request.organization_id != self.organization_id
            or self.approval_request.project_id != self.project_id
        ):
            raise ValueError("proposal and approval scope must match")
        if self.plan_sha256 != contract_fingerprint(self.plan):
            raise ValueError("plan_sha256 must fingerprint the exact plan")
        if self.approval_request.subject.evidence_sha256 != self.plan_sha256:
            raise ValueError("approval subject evidence must fingerprint the plan")
        if self.approval_request_sha256 != contract_fingerprint(self.approval_request):
            raise ValueError("approval_request_sha256 must fingerprint the request")
        decision_names = [item.column_name for item in self.decisions]
        if len(set(decision_names)) != len(decision_names):
            raise ValueError("every profiled column must have one decision")
        return self


class PredictionDesignDecisionRequest(StrictModel):
    """Reviewer-supplied fields; identity and time come from trusted context."""

    schema_version: Literal["1.0.0"] = "1.0.0"
    decision: ApprovalDecisionKind
    actor_roles: list[ActorRole] = Field(min_length=1, max_length=10)
    rationale: str = Field(min_length=10, max_length=1000)

    @model_validator(mode="after")
    def validate_roles(self) -> Self:
        if len(set(self.actor_roles)) != len(self.actor_roles):
            raise ValueError("actor_roles must be unique")
        return self


class PredictionDesignReview(StrictModel):
    """A proposal plus immutable decisions and its freshly derived outcome."""

    schema_version: Literal["1.0.0"] = "1.0.0"
    proposal: PredictionDesignProposal
    decisions: list[ApprovalDecision] = Field(default_factory=list)
    evaluation: ApprovalEvaluation

    @model_validator(mode="after")
    def validate_review(self) -> Self:
        expected = evaluate_approval(
            self.proposal.approval_request,
            self.decisions,
            self.evaluation.evaluated_at,
        )
        if self.evaluation != expected:
            raise ValueError("approval evaluation must be derived from the exact decisions")
        return self


def build_prediction_design_review(
    proposal: PredictionDesignProposal,
    decisions: list[ApprovalDecision],
    evaluated_at: datetime,
) -> PredictionDesignReview:
    """Build a review without persisting mutable approval status."""

    evaluation = evaluate_approval(
        proposal.approval_request,
        decisions,
        evaluated_at,
    )
    return PredictionDesignReview(
        proposal=proposal,
        decisions=decisions,
        evaluation=evaluation,
    )


def authorize_prediction_design_execution(
    review: PredictionDesignReview,
    authorized_at: datetime,
) -> PipelinePlan:
    """Return the immutable plan only while its matching approval is effective."""

    if authorized_at.tzinfo is None:
        raise ValueError("authorized_at must be timezone-aware")
    proposal = review.proposal
    if (
        contract_fingerprint(proposal.plan) != proposal.plan_sha256
        or contract_fingerprint(proposal.approval_request)
        != proposal.approval_request_sha256
        or proposal.approval_request.subject.resource_id != proposal.plan.plan_id
        or proposal.approval_request.subject.evidence_sha256 != proposal.plan_sha256
    ):
        raise ValueError("prediction design evidence fingerprint does not match")
    current = evaluate_approval(
        proposal.approval_request,
        review.decisions,
        authorized_at,
    )
    if current.status != ApprovalStatus.APPROVED:
        raise ValueError("prediction design is not approved for execution")
    if current != review.evaluation:
        # Evaluated timestamps naturally differ. Compare every security-relevant field.
        if (
            current.approval_id != review.evaluation.approval_id
            or current.request_fingerprint != review.evaluation.request_fingerprint
            or current.status != review.evaluation.status
            or current.qualifying_decision_ids
            != review.evaluation.qualifying_decision_ids
            or current.unsatisfied_roles != review.evaluation.unsatisfied_roles
            or current.remaining_distinct_approvers
            != review.evaluation.remaining_distinct_approvers
        ):
            raise ValueError("prediction design review is stale or mismatched")
    return proposal.plan
