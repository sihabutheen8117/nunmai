"""Approval, audit, and model-promotion governance contracts."""

from datetime import datetime
from enum import StrEnum
import hashlib
import json
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

ID = r"[0-9a-f-]{36}"
SHA256 = r"^[0-9a-f]{64}$"


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ActorRole(StrEnum):
    DATA_OWNER = "data_owner"
    ML_REVIEWER = "ml_reviewer"
    RELEASE_APPROVER = "release_approver"
    OPERATIONS_APPROVER = "operations_approver"
    SECURITY_APPROVER = "security_approver"
    ORGANIZATION_ADMIN = "organization_admin"


class ApprovalKind(StrEnum):
    DATA_USE = "data_use"
    PREDICTION_DESIGN = "prediction_design"
    CANDIDATE_ACCEPTANCE = "candidate_acceptance"
    PRODUCTION_PROMOTION = "production_promotion"
    RETRAINING_PROMOTION = "retraining_promotion"
    RETRAINING_PROPOSAL = "retraining_proposal"


class ResourceType(StrEnum):
    ORGANIZATION = "organization"
    PROJECT = "project"
    SOURCE = "source"
    DATASET_VERSION = "dataset_version"
    PROFILE = "profile"
    PIPELINE_PLAN = "pipeline_plan"
    RUN = "run"
    MODEL_VERSION = "model_version"
    DEPLOYMENT = "deployment"
    APPROVAL = "approval"
    PROMOTION = "promotion"
    LABEL_BATCH = "label_batch"
    MONITORING_WINDOW = "monitoring_window"
    MONITORING_EVALUATION = "monitoring_evaluation"
    RETRAINING_PROPOSAL = "retraining_proposal"
    ARTIFACT = "artifact"


RESOURCE_PREFIX = {
    ResourceType.ORGANIZATION: "org",
    ResourceType.PROJECT: "prj",
    ResourceType.SOURCE: "src",
    ResourceType.DATASET_VERSION: "dsv",
    ResourceType.PROFILE: "pro",
    ResourceType.PIPELINE_PLAN: "pln",
    ResourceType.RUN: "run",
    ResourceType.MODEL_VERSION: "mdl",
    ResourceType.DEPLOYMENT: "dep",
    ResourceType.APPROVAL: "apr",
    ResourceType.PROMOTION: "pmt",
    ResourceType.LABEL_BATCH: "lbl",
    ResourceType.MONITORING_WINDOW: "mon",
    ResourceType.MONITORING_EVALUATION: "ale",
    ResourceType.RETRAINING_PROPOSAL: "rtp",
    ResourceType.ARTIFACT: "obj",
}


class ResourceReference(StrictModel):
    resource_type: ResourceType
    resource_id: str = Field(min_length=40, max_length=40)
    evidence_sha256: str | None = Field(default=None, pattern=SHA256)

    @model_validator(mode="after")
    def validate_prefix(self) -> Self:
        expected = f"{RESOURCE_PREFIX[self.resource_type]}_"
        if not self.resource_id.startswith(expected):
            raise ValueError("resource_id prefix does not match resource_type")
        return self


class ApprovalRequirement(StrictModel):
    role: ActorRole
    count: int = Field(default=1, ge=1, le=5)


class ApprovalPolicySnapshot(StrictModel):
    policy_version: str = Field(min_length=1, max_length=80)
    requirements: list[ApprovalRequirement] = Field(min_length=1, max_length=5)
    required_distinct_approvers: int = Field(default=1, ge=1, le=10)
    allow_requester_decision: bool = False

    @model_validator(mode="after")
    def unique_roles(self) -> Self:
        roles = [requirement.role for requirement in self.requirements]
        if len(set(roles)) != len(roles):
            raise ValueError("approval requirement roles must be unique")
        return self


APPROVAL_SUBJECTS: dict[ApprovalKind, set[ResourceType]] = {
    ApprovalKind.DATA_USE: {ResourceType.DATASET_VERSION},
    ApprovalKind.PREDICTION_DESIGN: {ResourceType.PIPELINE_PLAN},
    ApprovalKind.CANDIDATE_ACCEPTANCE: {ResourceType.MODEL_VERSION},
    ApprovalKind.PRODUCTION_PROMOTION: {ResourceType.MODEL_VERSION},
    ApprovalKind.RETRAINING_PROMOTION: {ResourceType.MODEL_VERSION},
    ApprovalKind.RETRAINING_PROPOSAL: {ResourceType.RETRAINING_PROPOSAL},
}


class ApprovalRequest(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    approval_id: str = Field(pattern=rf"^apr_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    kind: ApprovalKind
    subject: ResourceReference
    evidence: list[ResourceReference] = Field(min_length=1, max_length=50)
    policy: ApprovalPolicySnapshot
    requested_by: str = Field(pattern=rf"^(usr|svc)_{ID}$")
    requested_at: datetime
    expires_at: datetime
    correlation_id: str = Field(min_length=1, max_length=120)
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9._:-]{16,200}$")

    @model_validator(mode="after")
    def validate_request(self) -> Self:
        if self.requested_at.tzinfo is None or self.expires_at.tzinfo is None:
            raise ValueError("approval timestamps must be timezone-aware")
        if self.expires_at <= self.requested_at:
            raise ValueError("approval expiry must be after requested_at")
        if self.subject.resource_type not in APPROVAL_SUBJECTS[self.kind]:
            raise ValueError("approval kind does not support this subject type")
        evidence_keys = [
            (item.resource_type, item.resource_id, item.evidence_sha256)
            for item in self.evidence
        ]
        if len(set(evidence_keys)) != len(evidence_keys):
            raise ValueError("approval evidence references must be unique")
        return self


class ApprovalDecisionKind(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"


class ApprovalDecision(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    decision_id: str = Field(pattern=rf"^apd_{ID}$")
    approval_id: str = Field(pattern=rf"^apr_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    decision: ApprovalDecisionKind
    decided_by: str = Field(pattern=rf"^usr_{ID}$")
    actor_roles: list[ActorRole] = Field(min_length=1, max_length=10)
    decided_at: datetime
    rationale: str = Field(min_length=10, max_length=1000)
    request_fingerprint: str = Field(pattern=SHA256)
    correlation_id: str = Field(min_length=1, max_length=120)

    @model_validator(mode="after")
    def validate_decision(self) -> Self:
        if self.decided_at.tzinfo is None:
            raise ValueError("decided_at must be timezone-aware")
        if len(set(self.actor_roles)) != len(self.actor_roles):
            raise ValueError("actor_roles must be unique")
        return self


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"


class ApprovalEvaluation(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    approval_id: str = Field(pattern=rf"^apr_{ID}$")
    request_fingerprint: str = Field(pattern=SHA256)
    status: ApprovalStatus
    evaluated_at: datetime
    qualifying_decision_ids: list[str] = Field(default_factory=list)
    unsatisfied_roles: list[ActorRole] = Field(default_factory=list)
    remaining_distinct_approvers: int = Field(default=0, ge=0)


def contract_fingerprint(model: BaseModel) -> str:
    payload = json.dumps(
        model.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def evaluate_approval(
    request: ApprovalRequest,
    decisions: list[ApprovalDecision],
    evaluated_at: datetime,
) -> ApprovalEvaluation:
    """Derive approval status from immutable decisions and a frozen policy."""

    if evaluated_at.tzinfo is None:
        raise ValueError("evaluated_at must be timezone-aware")
    fingerprint = contract_fingerprint(request)
    actor_ids: set[str] = set()
    valid: list[ApprovalDecision] = []
    required_roles = {requirement.role for requirement in request.policy.requirements}
    for decision in decisions:
        if (
            decision.approval_id != request.approval_id
            or decision.organization_id != request.organization_id
            or decision.project_id != request.project_id
            or decision.request_fingerprint != fingerprint
        ):
            raise ValueError("approval decision does not match its request")
        if decision.decided_at < request.requested_at or decision.decided_at >= request.expires_at:
            raise ValueError("approval decision falls outside the request window")
        if decision.decided_at > evaluated_at:
            raise ValueError("approval decision cannot be evaluated before it occurred")
        if decision.decided_by in actor_ids:
            raise ValueError("an actor can decide an approval only once")
        if (
            not request.policy.allow_requester_decision
            and decision.decided_by == request.requested_by
        ):
            raise ValueError("the requester cannot decide this approval")
        if not required_roles.intersection(decision.actor_roles):
            raise ValueError("approval actor does not satisfy a required role")
        actor_ids.add(decision.decided_by)
        valid.append(decision)

    if any(decision.decision == ApprovalDecisionKind.REJECT for decision in valid):
        status = ApprovalStatus.REJECTED
        unsatisfied: list[ActorRole] = []
        remaining_distinct_approvers = 0
    elif evaluated_at >= request.expires_at:
        status = ApprovalStatus.EXPIRED
        unsatisfied = []
        remaining_distinct_approvers = 0
    else:
        unsatisfied = []
        approvals = [
            decision
            for decision in valid
            if decision.decision == ApprovalDecisionKind.APPROVE
        ]
        for requirement in request.policy.requirements:
            qualified = {
                decision.decided_by
                for decision in approvals
                if requirement.role in decision.actor_roles
            }
            if len(qualified) < requirement.count:
                unsatisfied.append(requirement.role)
        remaining_distinct_approvers = max(
            0,
            request.policy.required_distinct_approvers
            - len({decision.decided_by for decision in approvals}),
        )
        status = (
            ApprovalStatus.APPROVED
            if not unsatisfied and remaining_distinct_approvers == 0
            else ApprovalStatus.PENDING
        )

    return ApprovalEvaluation(
        approval_id=request.approval_id,
        request_fingerprint=fingerprint,
        status=status,
        evaluated_at=evaluated_at,
        qualifying_decision_ids=[decision.decision_id for decision in valid],
        unsatisfied_roles=unsatisfied,
        remaining_distinct_approvers=remaining_distinct_approvers,
    )


class ModelVersionState(StrEnum):
    REGISTERED = "registered"
    CANDIDATE = "candidate"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    ARCHIVED = "archived"


class ModelStateAction(StrEnum):
    NOMINATE = "nominate"
    ACCEPT = "accept"
    REJECT = "reject"
    ARCHIVE = "archive"


MODEL_TRANSITIONS: dict[tuple[ModelVersionState, ModelStateAction], ModelVersionState] = {
    (ModelVersionState.REGISTERED, ModelStateAction.NOMINATE): ModelVersionState.CANDIDATE,
    (ModelVersionState.CANDIDATE, ModelStateAction.ACCEPT): ModelVersionState.ACCEPTED,
    (ModelVersionState.CANDIDATE, ModelStateAction.REJECT): ModelVersionState.REJECTED,
    (ModelVersionState.REGISTERED, ModelStateAction.ARCHIVE): ModelVersionState.ARCHIVED,
    (ModelVersionState.ACCEPTED, ModelStateAction.ARCHIVE): ModelVersionState.ARCHIVED,
    (ModelVersionState.REJECTED, ModelStateAction.ARCHIVE): ModelVersionState.ARCHIVED,
}


def transition_model_state(
    current: ModelVersionState,
    action: ModelStateAction,
) -> ModelVersionState:
    try:
        return MODEL_TRANSITIONS[(current, action)]
    except KeyError as exc:
        raise ValueError(f"invalid model transition: {current} -> {action}") from exc


def authorize_model_state_transition(
    *,
    model_version_id: str,
    current: ModelVersionState,
    action: ModelStateAction,
    approval_request: ApprovalRequest | None = None,
    approval: ApprovalEvaluation | None = None,
) -> ModelVersionState:
    """Apply approval policy to candidate acceptance or rejection."""

    target = transition_model_state(current, action)
    if action not in {ModelStateAction.ACCEPT, ModelStateAction.REJECT}:
        return target
    expected_status = (
        ApprovalStatus.APPROVED
        if action == ModelStateAction.ACCEPT
        else ApprovalStatus.REJECTED
    )
    if (
        approval_request is None
        or approval is None
        or approval_request.kind != ApprovalKind.CANDIDATE_ACCEPTANCE
        or approval_request.subject.resource_id != model_version_id
        or approval.approval_id != approval_request.approval_id
        or approval.request_fingerprint != contract_fingerprint(approval_request)
        or approval.status != expected_status
    ):
        raise ValueError("candidate transition does not have the required approval outcome")
    return target


class PromotionAction(StrEnum):
    PROMOTE = "promote"
    ROLLBACK = "rollback"


class PromotionGateEvidence(StrictModel):
    evaluation_passed: bool
    signature_passed: bool
    smoke_test_passed: bool
    rollback_pointer_retained: bool
    evidence: list[ResourceReference] = Field(min_length=1, max_length=50)


class ChampionPromotionCommand(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    promotion_id: str = Field(pattern=rf"^pmt_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    action: PromotionAction
    target_model_version_id: str = Field(pattern=rf"^mdl_{ID}$")
    target_model_state: Literal[ModelVersionState.ACCEPTED] = ModelVersionState.ACCEPTED
    expected_current_champion_id: str | None = Field(default=None, pattern=rf"^mdl_{ID}$")
    approval_id: str = Field(pattern=rf"^apr_{ID}$")
    approval_request_fingerprint: str = Field(pattern=SHA256)
    gates: PromotionGateEvidence
    requested_by: str = Field(pattern=rf"^usr_{ID}$")
    requested_at: datetime
    correlation_id: str = Field(min_length=1, max_length=120)
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9._:-]{16,200}$")

    @model_validator(mode="after")
    def validate_command(self) -> Self:
        if self.requested_at.tzinfo is None:
            raise ValueError("requested_at must be timezone-aware")
        if self.action == PromotionAction.ROLLBACK and self.expected_current_champion_id is None:
            raise ValueError("rollback requires expected_current_champion_id")
        if self.target_model_version_id == self.expected_current_champion_id:
            raise ValueError("target model must differ from the current champion")
        return self


class ChampionAliasChange(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    promotion_id: str = Field(pattern=rf"^pmt_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    action: PromotionAction
    previous_model_version_id: str | None = Field(default=None, pattern=rf"^mdl_{ID}$")
    champion_model_version_id: str = Field(pattern=rf"^mdl_{ID}$")
    approval_id: str = Field(pattern=rf"^apr_{ID}$")
    changed_by: str = Field(pattern=rf"^usr_{ID}$")
    changed_at: datetime
    correlation_id: str = Field(min_length=1, max_length=120)


def authorize_champion_change(
    command: ChampionPromotionCommand,
    approval_request: ApprovalRequest,
    approval: ApprovalEvaluation,
) -> ChampionAliasChange:
    """Authorize a compare-and-swap champion change from retained evidence."""

    if (
        approval.status != ApprovalStatus.APPROVED
        or approval.approval_id != command.approval_id
        or approval.request_fingerprint != command.approval_request_fingerprint
        or approval_request.kind != ApprovalKind.PRODUCTION_PROMOTION
        or approval_request.subject.resource_id != command.target_model_version_id
        or approval_request.organization_id != command.organization_id
        or approval_request.project_id != command.project_id
        or approval.request_fingerprint != contract_fingerprint(approval_request)
        or approval.evaluated_at > command.requested_at
        or command.requested_at >= approval_request.expires_at
    ):
        raise ValueError("an approved production-promotion decision is required")
    if not all(
        (
            command.gates.evaluation_passed,
            command.gates.signature_passed,
            command.gates.smoke_test_passed,
            command.gates.rollback_pointer_retained,
        )
    ):
        raise ValueError("all production promotion gates must pass")
    return ChampionAliasChange(
        promotion_id=command.promotion_id,
        organization_id=command.organization_id,
        project_id=command.project_id,
        action=command.action,
        previous_model_version_id=command.expected_current_champion_id,
        champion_model_version_id=command.target_model_version_id,
        approval_id=command.approval_id,
        changed_by=command.requested_by,
        changed_at=command.requested_at,
        correlation_id=command.correlation_id,
    )


class AuditAction(StrEnum):
    ORGANIZATION_CREATED = "organization.created"
    PROJECT_CREATED = "project.created"
    SOURCE_CREATED = "source.created"
    SOURCE_TESTED = "source.tested"
    SOURCE_DISCOVERED = "source.discovered"
    SNAPSHOT_REQUESTED = "snapshot.requested"
    SNAPSHOT_PUBLISHED = "snapshot.published"
    SNAPSHOT_FAILED = "snapshot.failed"
    PLAN_VALIDATED = "plan.validated"
    APPROVAL_REQUESTED = "approval.requested"
    APPROVAL_DECIDED = "approval.decided"
    PREPARATION_COMPLETED = "preparation.completed"
    MODEL_REGISTERED = "model.registered"
    MODEL_NOMINATED = "model.nominated"
    MODEL_ACCEPTED = "model.accepted"
    MODEL_REJECTED = "model.rejected"
    DEPLOYMENT_PACKAGED = "deployment.packaged"
    BATCH_PREDICTION_SUBMITTED = "prediction.batch_submitted"
    BATCH_PREDICTION_QUEUED = "prediction.batch_queued"
    BATCH_PREDICTION_STARTED = "prediction.batch_started"
    BATCH_PREDICTION_RETRY_REQUESTED = "prediction.batch_retry_requested"
    BATCH_PREDICTION_CANCELLATION_REQUESTED = "prediction.batch_cancellation_requested"
    BATCH_PREDICTION_CANCELLED = "prediction.batch_cancelled"
    BATCH_PREDICTION_FAILED = "prediction.batch_failed"
    BATCH_PREDICTION_COMPLETED = "prediction.batch_completed"
    LABEL_BATCH_INGESTED = "label.batch_ingested"
    MONITORING_REPORT_CREATED = "monitoring.report_created"
    MONITORING_ALERTS_EVALUATED = "monitoring.alerts_evaluated"
    RETRAINING_PROPOSAL_CREATED = "retraining.proposal_created"
    RETRAINING_EXECUTION_AUTHORIZED = "retraining.execution_authorized"
    RETRAINING_COMPARISON_COMPLETED = "retraining.comparison_completed"
    MODEL_ARCHIVED = "model.archived"
    CHAMPION_PROMOTED = "champion.promoted"
    CHAMPION_ROLLED_BACK = "champion.rolled_back"
    ARTIFACT_ORPHAN_REGISTERED = "artifact.orphan_registered"
    ARTIFACT_ORPHAN_RESOLVED = "artifact.orphan_resolved"


class AuditOutcome(StrEnum):
    SUCCESS = "success"
    DENIED = "denied"
    FAILURE = "failure"


class AuditEventContract(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    id: str = Field(pattern=rf"^aud_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    actor_id: str = Field(pattern=rf"^(usr|svc)_{ID}$")
    action: AuditAction
    resource_type: ResourceType
    resource_id: str = Field(min_length=40, max_length=40)
    resource_evidence_sha256: str | None = Field(default=None, pattern=SHA256)
    outcome: AuditOutcome
    occurred_at: datetime
    correlation_id: str = Field(min_length=1, max_length=120)
    reason_code: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_.-]{1,79}$")
    policy_version: str | None = Field(default=None, min_length=1, max_length=80)
    previous_event_id: str | None = Field(default=None, pattern=rf"^aud_{ID}$")
    payload_sha256: str = Field(pattern=SHA256)

    @model_validator(mode="after")
    def validate_event(self) -> Self:
        if self.occurred_at.tzinfo is None:
            raise ValueError("occurred_at must be timezone-aware")
        ResourceReference(
            resource_type=self.resource_type,
            resource_id=self.resource_id,
            evidence_sha256=self.resource_evidence_sha256,
        )
        expected_fingerprint = audit_payload_fingerprint(
            event_id=self.id,
            organization_id=self.organization_id,
            actor_id=self.actor_id,
            action=self.action,
            resource_type=self.resource_type,
            resource_id=self.resource_id,
            resource_evidence_sha256=self.resource_evidence_sha256,
            outcome=self.outcome,
            occurred_at=self.occurred_at,
            correlation_id=self.correlation_id,
            reason_code=self.reason_code,
            policy_version=self.policy_version,
            previous_event_id=self.previous_event_id,
        )
        if self.payload_sha256 != expected_fingerprint:
            raise ValueError("payload_sha256 does not match the audit event payload")
        return self


def audit_payload_fingerprint(
    *,
    event_id: str,
    organization_id: str,
    actor_id: str,
    action: AuditAction,
    resource_type: ResourceType,
    resource_id: str,
    resource_evidence_sha256: str | None,
    outcome: AuditOutcome,
    occurred_at: datetime,
    correlation_id: str,
    reason_code: str | None = None,
    policy_version: str | None = None,
    previous_event_id: str | None = None,
) -> str:
    payload = {
        "id": event_id,
        "organization_id": organization_id,
        "actor_id": actor_id,
        "action": action,
        "resource_type": resource_type,
        "resource_id": resource_id,
        "resource_evidence_sha256": resource_evidence_sha256,
        "outcome": outcome,
        "occurred_at": occurred_at.isoformat(),
        "correlation_id": correlation_id,
        "reason_code": reason_code,
        "policy_version": policy_version,
        "previous_event_id": previous_event_id,
        "schema_version": "1.0.0",
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
