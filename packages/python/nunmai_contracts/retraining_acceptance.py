"""Candidate registration and acceptance evidence for retrained challengers."""

from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from nunmai_contracts.candidate_acceptance import CandidateAcceptanceDecisionRequest
from nunmai_contracts.governance import (
    ActorRole,
    ApprovalDecision,
    ApprovalDecisionKind,
    ApprovalEvaluation,
    ApprovalKind,
    ApprovalRequest,
    ApprovalStatus,
    ModelStateAction,
    ModelVersionState,
    authorize_model_state_transition,
    contract_fingerprint,
    evaluate_approval,
)
from nunmai_contracts.retraining_execution import (
    RetrainingCandidateComparisonManifest,
    RetrainingComparisonArtifact,
    RetrainingComparisonOutcome,
)
from nunmai_contracts.source_snapshot import ID, SHA256


class StrictModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        allow_inf_nan=False,
    )


class RetrainedChallengerNominationRequest(StrictModel):
    """Operations fields for explicitly opening independent candidate review."""

    schema_version: Literal["1.0.0"] = "1.0.0"
    actor_roles: list[ActorRole] = Field(min_length=1, max_length=10)
    rationale: str = Field(min_length=12, max_length=1000)

    @model_validator(mode="after")
    def validate_roles(self) -> Self:
        if (
            len(set(self.actor_roles)) != len(self.actor_roles)
            or ActorRole.OPERATIONS_APPROVER not in self.actor_roles
        ):
            raise ValueError("challenger nomination requires an operations approver")
        return self


class RetrainedChallengerCandidate(StrictModel):
    """A passing comparison nominated as a candidate, with no promotion authority."""

    schema_version: Literal["1.0.0"] = "1.0.0"
    candidate_id: str = Field(pattern=rf"^rcc_{ID}$")
    model_version_id: str = Field(pattern=rf"^mdl_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    comparison_id: str = Field(pattern=rf"^rtc_{ID}$")
    challenger_id: str = Field(pattern=rf"^chl_{ID}$")
    proposal_id: str = Field(pattern=rf"^rtp_{ID}$")
    comparison: RetrainingCandidateComparisonManifest
    comparison_sha256: str = Field(pattern=SHA256)
    model_artifact: RetrainingComparisonArtifact
    model_state: Literal[ModelVersionState.CANDIDATE] = ModelVersionState.CANDIDATE
    approval_request: ApprovalRequest
    approval_request_sha256: str = Field(pattern=SHA256)
    nomination_roles: list[ActorRole] = Field(min_length=1, max_length=10)
    nomination_rationale: str = Field(min_length=12, max_length=1000)
    requested_by: str = Field(pattern=rf"^usr_{ID}$")
    requested_at: datetime
    correlation_id: str = Field(min_length=1, max_length=120)
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9._:-]{16,200}$")
    created_at: datetime
    created_by: str = Field(pattern=rf"^svc_{ID}$")
    candidate_acceptance_required: Literal[True] = True
    candidate_acceptance_authorized: Literal[False] = False
    packaging_authorized: Literal[False] = False
    promotion_authorized: Literal[False] = False
    traffic_authorized: Literal[False] = False
    automatic_execution: Literal[False] = False

    @model_validator(mode="after")
    def validate_candidate(self) -> Self:
        from nunmai_contracts.governance import ResourceType

        approval = self.approval_request
        comparison = self.comparison
        if self.requested_at.tzinfo is None or self.created_at.tzinfo is None:
            raise ValueError("candidate timestamps must be timezone-aware")
        if self.created_at < self.requested_at or self.requested_at < comparison.created_at:
            raise ValueError("candidate nomination timestamps are invalid")
        if (
            comparison.outcome != RetrainingComparisonOutcome.COMPARISON_PASSED
            or self.comparison_sha256 != contract_fingerprint(comparison)
            or self.organization_id != comparison.organization_id
            or self.project_id != comparison.project_id
            or self.comparison_id != comparison.comparison_id
            or self.challenger_id != comparison.challenger_id
            or self.proposal_id != comparison.proposal_id
            or self.model_artifact != comparison.challenger_model_artifact
        ):
            raise ValueError("candidate does not retain one passing comparison")
        if (
            len(set(self.nomination_roles)) != len(self.nomination_roles)
            or ActorRole.OPERATIONS_APPROVER not in self.nomination_roles
            or self.requested_by != comparison.authorization.requested_by
        ):
            raise ValueError("candidate nomination authority is inconsistent")
        if (
            approval.kind != ApprovalKind.CANDIDATE_ACCEPTANCE
            or approval.organization_id != self.organization_id
            or approval.project_id != self.project_id
            or approval.subject.resource_type != ResourceType.MODEL_VERSION
            or approval.subject.resource_id != self.model_version_id
            or approval.subject.evidence_sha256 != self.model_artifact.sha256
            or approval.requested_by != self.requested_by
            or approval.requested_at != self.requested_at
            or approval.correlation_id != self.correlation_id
            or approval.policy.policy_version != "retrained-candidate-acceptance-v1"
            or approval.policy.allow_requester_decision
            or approval.policy.required_distinct_approvers != 1
            or len(approval.policy.requirements) != 1
            or approval.policy.requirements[0].role != ActorRole.ML_REVIEWER
            or approval.policy.requirements[0].count != 1
            or self.approval_request_sha256 != contract_fingerprint(approval)
        ):
            raise ValueError("candidate acceptance request is not safely bound")
        return self


class RetrainedCandidateAcceptanceTransition(StrictModel):
    """Append-only evidence for a terminal retrained-candidate transition."""

    schema_version: Literal["1.0.0"] = "1.0.0"
    transition_id: str = Field(pattern=rf"^mst_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    candidate_id: str = Field(pattern=rf"^rcc_{ID}$")
    comparison_id: str = Field(pattern=rf"^rtc_{ID}$")
    model_version_id: str = Field(pattern=rf"^mdl_{ID}$")
    approval_id: str = Field(pattern=rf"^apr_{ID}$")
    candidate_manifest_sha256: str = Field(pattern=SHA256)
    comparison_sha256: str = Field(pattern=SHA256)
    approval_request_sha256: str = Field(pattern=SHA256)
    action: Literal[ModelStateAction.ACCEPT, ModelStateAction.REJECT]
    from_state: Literal[ModelVersionState.CANDIDATE] = ModelVersionState.CANDIDATE
    to_state: Literal[ModelVersionState.ACCEPTED, ModelVersionState.REJECTED]
    approval_evaluation: ApprovalEvaluation
    triggering_decision_id: str = Field(pattern=rf"^apd_{ID}$")
    transitioned_at: datetime
    transitioned_by: str = Field(pattern=rf"^usr_{ID}$")
    correlation_id: str = Field(min_length=1, max_length=120)

    @model_validator(mode="after")
    def validate_transition(self) -> Self:
        if self.transitioned_at.tzinfo is None:
            raise ValueError("transitioned_at must be timezone-aware")
        expected_state = (
            ModelVersionState.ACCEPTED
            if self.action == ModelStateAction.ACCEPT
            else ModelVersionState.REJECTED
        )
        expected_status = (
            ApprovalStatus.APPROVED
            if self.action == ModelStateAction.ACCEPT
            else ApprovalStatus.REJECTED
        )
        if self.to_state != expected_state:
            raise ValueError("candidate action and target state do not match")
        if (
            self.approval_evaluation.status != expected_status
            or self.approval_evaluation.approval_id != self.approval_id
        ):
            raise ValueError("candidate action and approval outcome do not match")
        return self


class RetrainedCandidateAcceptanceReview(StrictModel):
    """Retrained candidate, immutable decisions, and freshly derived state."""

    schema_version: Literal["1.0.0"] = "1.0.0"
    candidate: RetrainedChallengerCandidate
    decisions: list[ApprovalDecision] = Field(default_factory=list)
    evaluation: ApprovalEvaluation
    model_state: Literal[
        ModelVersionState.CANDIDATE,
        ModelVersionState.ACCEPTED,
        ModelVersionState.REJECTED,
    ]
    transition: RetrainedCandidateAcceptanceTransition | None = None

    @model_validator(mode="after")
    def validate_review(self) -> Self:
        request = self.candidate.approval_request
        expected = evaluate_approval(request, self.decisions, self.evaluation.evaluated_at)
        if self.evaluation != expected:
            raise ValueError("approval evaluation must be derived from exact decisions")
        if self.transition is None:
            if self.model_state != ModelVersionState.CANDIDATE:
                raise ValueError("a terminal model state requires transition evidence")
            if self.evaluation.status in {ApprovalStatus.APPROVED, ApprovalStatus.REJECTED}:
                raise ValueError("a terminal approval outcome requires a model transition")
            return self
        transition = self.transition
        if self.evaluation.evaluated_at < transition.transitioned_at:
            raise ValueError("review cannot predate its model transition")
        if (
            transition.organization_id != self.candidate.organization_id
            or transition.project_id != self.candidate.project_id
            or transition.candidate_id != self.candidate.candidate_id
            or transition.comparison_id != self.candidate.comparison_id
            or transition.model_version_id != self.candidate.model_version_id
            or transition.approval_id != request.approval_id
            or transition.candidate_manifest_sha256 != contract_fingerprint(self.candidate)
            or transition.comparison_sha256 != self.candidate.comparison_sha256
            or transition.approval_request_sha256
            != self.candidate.approval_request_sha256
        ):
            raise ValueError("candidate transition lineage does not match")
        terminal_decisions = [
            item for item in self.decisions if item.decided_at <= transition.transitioned_at
        ]
        terminal_evaluation = evaluate_approval(
            request, terminal_decisions, transition.transitioned_at
        )
        triggering = next(
            (
                item
                for item in terminal_decisions
                if item.decision_id == transition.triggering_decision_id
            ),
            None,
        )
        if (
            transition.approval_evaluation != terminal_evaluation
            or triggering is None
            or triggering.decided_by != transition.transitioned_by
            or triggering.decided_at != transition.transitioned_at
        ):
            raise ValueError("transition trigger does not match approval evidence")
        target = authorize_model_state_transition(
            model_version_id=self.candidate.model_version_id,
            current=ModelVersionState.CANDIDATE,
            action=transition.action,
            approval_request=request,
            approval=terminal_evaluation,
        )
        if self.model_state != target or transition.to_state != target:
            raise ValueError("authoritative state does not match transition evidence")
        if len(terminal_decisions) != len(self.decisions):
            raise ValueError("decisions cannot follow a terminal transition")
        return self


def build_retrained_candidate_acceptance_review(
    *,
    candidate: RetrainedChallengerCandidate,
    decisions: list[ApprovalDecision],
    model_state: ModelVersionState,
    transition: RetrainedCandidateAcceptanceTransition | None,
    evaluated_at: datetime,
) -> RetrainedCandidateAcceptanceReview:
    request = candidate.approval_request
    return RetrainedCandidateAcceptanceReview(
        candidate=candidate,
        decisions=decisions,
        evaluation=evaluate_approval(request, decisions, evaluated_at),
        model_state=model_state,
        transition=transition,
    )


def create_retrained_candidate_acceptance_transition(
    *,
    transition_id: str,
    candidate: RetrainedChallengerCandidate,
    decisions: list[ApprovalDecision],
    triggering_decision: ApprovalDecision,
) -> RetrainedCandidateAcceptanceTransition:
    request = candidate.approval_request
    evaluation = evaluate_approval(request, decisions, triggering_decision.decided_at)
    action = (
        ModelStateAction.ACCEPT
        if triggering_decision.decision == ApprovalDecisionKind.APPROVE
        else ModelStateAction.REJECT
    )
    target = authorize_model_state_transition(
        model_version_id=candidate.model_version_id,
        current=ModelVersionState.CANDIDATE,
        action=action,
        approval_request=request,
        approval=evaluation,
    )
    return RetrainedCandidateAcceptanceTransition(
        transition_id=transition_id,
        organization_id=candidate.organization_id,
        project_id=candidate.project_id,
        candidate_id=candidate.candidate_id,
        comparison_id=candidate.comparison_id,
        model_version_id=candidate.model_version_id,
        approval_id=request.approval_id,
        candidate_manifest_sha256=contract_fingerprint(candidate),
        comparison_sha256=candidate.comparison_sha256,
        approval_request_sha256=candidate.approval_request_sha256,
        action=action,
        to_state=target,
        approval_evaluation=evaluation,
        triggering_decision_id=triggering_decision.decision_id,
        transitioned_at=triggering_decision.decided_at,
        transitioned_by=triggering_decision.decided_by,
        correlation_id=triggering_decision.correlation_id,
    )


__all__ = [
    "CandidateAcceptanceDecisionRequest",
    "RetrainedCandidateAcceptanceReview",
    "RetrainedCandidateAcceptanceTransition",
    "RetrainedChallengerCandidate",
    "RetrainedChallengerNominationRequest",
    "build_retrained_candidate_acceptance_review",
    "create_retrained_candidate_acceptance_transition",
]
