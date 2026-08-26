"""Immutable review and state-transition evidence for candidate acceptance."""

from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from nunmai_contracts.candidate import (
    CandidateExperimentManifest,
    CandidateRecommendation,
)
from nunmai_contracts.governance import (
    ApprovalDecision,
    ApprovalDecisionKind,
    ApprovalEvaluation,
    ApprovalStatus,
    ActorRole,
    ModelStateAction,
    ModelVersionState,
    authorize_model_state_transition,
    contract_fingerprint,
    evaluate_approval,
)
from nunmai_contracts.source_snapshot import ID, SHA256


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CandidateAcceptanceDecisionRequest(StrictModel):
    """Reviewer fields only; identity and time must come from trusted context."""

    schema_version: Literal["1.0.0"] = "1.0.0"
    decision: ApprovalDecisionKind
    actor_roles: list[ActorRole] = Field(min_length=1, max_length=10)
    rationale: str = Field(min_length=10, max_length=1000)

    @model_validator(mode="after")
    def validate_roles(self) -> Self:
        if len(set(self.actor_roles)) != len(self.actor_roles):
            raise ValueError("actor_roles must be unique")
        return self


class CandidateAcceptanceTransition(StrictModel):
    """Append-only evidence for one terminal candidate lifecycle transition."""

    schema_version: Literal["1.0.0"] = "1.0.0"
    transition_id: str = Field(pattern=rf"^mst_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    experiment_id: str = Field(pattern=rf"^exp_{ID}$")
    model_version_id: str = Field(pattern=rf"^mdl_{ID}$")
    approval_id: str = Field(pattern=rf"^apr_{ID}$")
    candidate_manifest_sha256: str = Field(pattern=SHA256)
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
    def validate_transition_shape(self) -> Self:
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
        if self.approval_evaluation.status != expected_status:
            raise ValueError("candidate action and approval outcome do not match")
        if self.approval_evaluation.approval_id != self.approval_id:
            raise ValueError("transition evaluation does not match approval")
        return self


class CandidateAcceptanceReview(StrictModel):
    """Candidate, immutable decisions, current state, and freshly derived outcome."""

    schema_version: Literal["1.0.0"] = "1.0.0"
    candidate: CandidateExperimentManifest
    decisions: list[ApprovalDecision] = Field(default_factory=list)
    evaluation: ApprovalEvaluation
    model_state: Literal[
        ModelVersionState.CANDIDATE,
        ModelVersionState.ACCEPTED,
        ModelVersionState.REJECTED,
    ]
    transition: CandidateAcceptanceTransition | None = None

    @model_validator(mode="after")
    def validate_review(self) -> Self:
        request = self.candidate.approval_request
        if (
            self.candidate.recommendation != CandidateRecommendation.NOMINATE
            or request is None
            or self.candidate.approval_request_sha256 is None
        ):
            raise ValueError("candidate was not nominated for acceptance")
        if contract_fingerprint(request) != self.candidate.approval_request_sha256:
            raise ValueError("candidate acceptance request fingerprint does not match")
        expected = evaluate_approval(
            request,
            self.decisions,
            self.evaluation.evaluated_at,
        )
        if self.evaluation != expected:
            raise ValueError("approval evaluation must be derived from the exact decisions")

        if self.transition is None:
            if self.model_state != ModelVersionState.CANDIDATE:
                raise ValueError("a terminal model state requires transition evidence")
            if self.evaluation.status in {
                ApprovalStatus.APPROVED,
                ApprovalStatus.REJECTED,
            }:
                raise ValueError("a terminal approval outcome requires a model transition")
            return self

        transition = self.transition
        if self.evaluation.evaluated_at < transition.transitioned_at:
            raise ValueError("review cannot be evaluated before its model transition")
        if (
            transition.organization_id != self.candidate.organization_id
            or transition.project_id != self.candidate.project_id
            or transition.experiment_id != self.candidate.experiment_id
            or transition.model_version_id != self.candidate.model_version_id
            or transition.approval_id != request.approval_id
            or transition.candidate_manifest_sha256
            != contract_fingerprint(self.candidate)
            or transition.approval_request_sha256
            != self.candidate.approval_request_sha256
        ):
            raise ValueError("candidate transition lineage does not match")
        terminal_decisions = [
            decision
            for decision in self.decisions
            if decision.decided_at <= transition.transitioned_at
        ]
        terminal_evaluation = evaluate_approval(
            request,
            terminal_decisions,
            transition.transitioned_at,
        )
        if transition.approval_evaluation != terminal_evaluation:
            raise ValueError("transition does not retain its terminal approval evaluation")
        triggering = next(
            (
                decision
                for decision in terminal_decisions
                if decision.decision_id == transition.triggering_decision_id
            ),
            None,
        )
        if (
            triggering is None
            or triggering.decided_by != transition.transitioned_by
            or triggering.decided_at != transition.transitioned_at
        ):
            raise ValueError("transition trigger does not match its approval decision")
        target = authorize_model_state_transition(
            model_version_id=self.candidate.model_version_id,
            current=ModelVersionState.CANDIDATE,
            action=transition.action,
            approval_request=request,
            approval=terminal_evaluation,
        )
        if self.model_state != target or transition.to_state != target:
            raise ValueError("authoritative model state does not match transition evidence")
        if len(terminal_decisions) != len(self.decisions):
            raise ValueError("decisions cannot be appended after a terminal transition")
        return self


def build_candidate_acceptance_review(
    *,
    candidate: CandidateExperimentManifest,
    decisions: list[ApprovalDecision],
    model_state: ModelVersionState,
    transition: CandidateAcceptanceTransition | None,
    evaluated_at: datetime,
) -> CandidateAcceptanceReview:
    request = candidate.approval_request
    if request is None:
        raise ValueError("candidate was not nominated for acceptance")
    return CandidateAcceptanceReview(
        candidate=candidate,
        decisions=decisions,
        evaluation=evaluate_approval(request, decisions, evaluated_at),
        model_state=model_state,
        transition=transition,
    )


def create_candidate_acceptance_transition(
    *,
    transition_id: str,
    candidate: CandidateExperimentManifest,
    decisions: list[ApprovalDecision],
    triggering_decision: ApprovalDecision,
) -> CandidateAcceptanceTransition:
    request = candidate.approval_request
    if request is None or candidate.approval_request_sha256 is None:
        raise ValueError("candidate was not nominated for acceptance")
    evaluation = evaluate_approval(
        request,
        decisions,
        triggering_decision.decided_at,
    )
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
    return CandidateAcceptanceTransition(
        transition_id=transition_id,
        organization_id=candidate.organization_id,
        project_id=candidate.project_id,
        experiment_id=candidate.experiment_id,
        model_version_id=candidate.model_version_id,
        approval_id=request.approval_id,
        candidate_manifest_sha256=contract_fingerprint(candidate),
        approval_request_sha256=candidate.approval_request_sha256,
        action=action,
        to_state=target,
        approval_evaluation=evaluation,
        triggering_decision_id=triggering_decision.decision_id,
        transitioned_at=triggering_decision.decided_at,
        transitioned_by=triggering_decision.decided_by,
        correlation_id=triggering_decision.correlation_id,
    )
