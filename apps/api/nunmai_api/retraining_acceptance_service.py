"""Explicit nomination of a passing retrained challenger for human acceptance."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from nunmai_api.baseline_service import SERVICE_ACTOR_ID
from nunmai_contracts.governance import (
    ActorRole,
    ApprovalKind,
    ApprovalPolicySnapshot,
    ApprovalRequest,
    ApprovalRequirement,
    ModelVersionState,
    ResourceReference,
    ResourceType,
    contract_fingerprint,
)
from nunmai_contracts.identifiers import idempotent_id
from nunmai_contracts.retraining_acceptance import (
    RetrainedChallengerCandidate,
    RetrainedChallengerNominationRequest,
)
from nunmai_contracts.retraining_execution import (
    RetrainingCandidateComparisonManifest,
    RetrainingComparisonOutcome,
)


def _utc_now() -> datetime:
    return datetime.now(UTC)


class RetrainingAcceptanceError(ValueError):
    def __init__(self, blockers: list[str]) -> None:
        self.blockers = sorted(set(blockers))
        super().__init__("; ".join(self.blockers))


class RetrainingAcceptanceService:
    version = "retrained-candidate-acceptance-v1"

    def __init__(
        self,
        *,
        clock: Callable[[], datetime] = _utc_now,
        created_by: str = SERVICE_ACTOR_ID,
    ) -> None:
        self.clock = clock
        self.created_by = created_by

    def nominate(
        self,
        *,
        comparison: RetrainingCandidateComparisonManifest,
        request: RetrainedChallengerNominationRequest,
        requested_by: str,
        requested_at: datetime,
        correlation_id: str,
        idempotency_key: str,
        retained: RetrainedChallengerCandidate | None = None,
    ) -> RetrainedChallengerCandidate:
        candidate_id = idempotent_id("rcc", comparison.comparison_id, "candidate")
        model_version_id = idempotent_id(
            "mdl", comparison.challenger_id, "retrained-candidate"
        )
        blockers: list[str] = []
        if requested_at.tzinfo is None:
            blockers.append("retrained_candidate_timestamp_invalid")
        if not requested_by.startswith("usr_"):
            blockers.append("retrained_candidate_human_requester_required")
        if requested_by != comparison.authorization.requested_by:
            blockers.append("retrained_candidate_execution_authorizer_required")
        if ActorRole.OPERATIONS_APPROVER not in request.actor_roles:
            blockers.append("retrained_candidate_operations_role_required")
        if comparison.outcome != RetrainingComparisonOutcome.COMPARISON_PASSED:
            blockers.append("retrained_candidate_comparison_did_not_pass")
        if blockers:
            raise RetrainingAcceptanceError(blockers)

        if retained is not None:
            if (
                retained.comparison != comparison
                or retained.requested_by != requested_by
                or retained.nomination_roles != request.actor_roles
                or retained.nomination_rationale != request.rationale
                or retained.idempotency_key != idempotency_key
            ):
                raise RetrainingAcceptanceError(
                    ["retrained_candidate_nomination_retry_mismatch"]
                )
            return retained

        created_at = max(requested_at, comparison.created_at)
        approval = ApprovalRequest(
            approval_id=idempotent_id(
                "apr", model_version_id, "retrained-candidate-acceptance"
            ),
            organization_id=comparison.organization_id,
            project_id=comparison.project_id,
            kind=ApprovalKind.CANDIDATE_ACCEPTANCE,
            subject=ResourceReference(
                resource_type=ResourceType.MODEL_VERSION,
                resource_id=model_version_id,
                evidence_sha256=comparison.challenger_model_artifact.sha256,
            ),
            evidence=[
                ResourceReference(
                    resource_type=ResourceType.RUN,
                    resource_id=comparison.execution_run_id,
                    evidence_sha256=contract_fingerprint(comparison),
                ),
                ResourceReference(
                    resource_type=ResourceType.MONITORING_WINDOW,
                    resource_id=comparison.comparison_window_id,
                    evidence_sha256=comparison.comparison_window_sha256,
                ),
                ResourceReference(
                    resource_type=ResourceType.MODEL_VERSION,
                    resource_id=comparison.incumbent_model_version_id,
                    evidence_sha256=comparison.incumbent_package_sha256,
                ),
            ],
            policy=ApprovalPolicySnapshot(
                policy_version=self.version,
                requirements=[ApprovalRequirement(role=ActorRole.ML_REVIEWER)],
                required_distinct_approvers=1,
                allow_requester_decision=False,
            ),
            requested_by=requested_by,
            requested_at=requested_at,
            expires_at=requested_at + timedelta(days=14),
            correlation_id=correlation_id,
            idempotency_key=f"retrained-candidate:{comparison.comparison_id}",
        )
        candidate = RetrainedChallengerCandidate(
            candidate_id=candidate_id,
            model_version_id=model_version_id,
            organization_id=comparison.organization_id,
            project_id=comparison.project_id,
            comparison_id=comparison.comparison_id,
            challenger_id=comparison.challenger_id,
            proposal_id=comparison.proposal_id,
            comparison=comparison,
            comparison_sha256=contract_fingerprint(comparison),
            model_artifact=comparison.challenger_model_artifact,
            model_state=ModelVersionState.CANDIDATE,
            approval_request=approval,
            approval_request_sha256=contract_fingerprint(approval),
            nomination_roles=request.actor_roles,
            nomination_rationale=request.rationale,
            requested_by=requested_by,
            requested_at=requested_at,
            correlation_id=correlation_id,
            idempotency_key=idempotency_key,
            created_at=created_at,
            created_by=self.created_by,
        )
        return candidate
