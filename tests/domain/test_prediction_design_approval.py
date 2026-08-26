from datetime import timedelta
from pathlib import Path

import pytest

from nunmai_api.prediction_design_service import PredictionDesignPlanner
from nunmai_contracts.governance import (
    ActorRole,
    ApprovalDecision,
    ApprovalDecisionKind,
    ApprovalStatus,
)
from nunmai_contracts.prediction_design import (
    authorize_prediction_design_execution,
    build_prediction_design_review,
)
from tests.domain.test_prediction_design import ACTOR_ID, evidence, request


REVIEWER_ID = "usr_44444444-4444-4444-8444-444444444444"


def proposal(tmp_path: Path):
    snapshot_profile = evidence(tmp_path)
    return PredictionDesignPlanner().propose(
        evidence=snapshot_profile,
        request=request(snapshot_profile.snapshot.dataset_version_id),
        requested_by=ACTOR_ID,
        correlation_id="corr-approval",
        idempotency_key="prediction-design-approval-0001",
    )


def decision(design, kind: ApprovalDecisionKind) -> ApprovalDecision:
    approval = design.approval_request
    return ApprovalDecision(
        decision_id="apd_55555555-5555-4555-8555-555555555555",
        approval_id=approval.approval_id,
        organization_id=design.organization_id,
        project_id=design.project_id,
        decision=kind,
        decided_by=REVIEWER_ID,
        actor_roles=[ActorRole.ML_REVIEWER],
        decided_at=approval.requested_at + timedelta(seconds=1),
        rationale="The target and point-in-time feature choices are acceptable.",
        request_fingerprint=design.approval_request_sha256,
        correlation_id="corr-approval",
    )


def test_only_an_independently_approved_current_design_can_execute(
    tmp_path: Path,
) -> None:
    design = proposal(tmp_path)
    decided = decision(design, ApprovalDecisionKind.APPROVE)
    reviewed_at = decided.decided_at

    pending = build_prediction_design_review(design, [], reviewed_at)
    with pytest.raises(ValueError, match="not approved"):
        authorize_prediction_design_execution(pending, reviewed_at)

    approved = build_prediction_design_review(design, [decided], reviewed_at)
    assert approved.evaluation.status == ApprovalStatus.APPROVED
    assert authorize_prediction_design_execution(approved, reviewed_at) == design.plan

    tampered = approved.model_copy(
        update={
            "proposal": design.model_copy(update={"plan_sha256": "0" * 64})
        }
    )
    with pytest.raises(ValueError, match="fingerprint does not match"):
        authorize_prediction_design_execution(tampered, reviewed_at)

    with pytest.raises(ValueError, match="not approved"):
        authorize_prediction_design_execution(approved, design.approval_request.expires_at)


def test_self_approval_and_rejected_designs_fail_closed(tmp_path: Path) -> None:
    design = proposal(tmp_path)
    self_decision = decision(design, ApprovalDecisionKind.APPROVE).model_copy(
        update={"decided_by": ACTOR_ID}
    )
    with pytest.raises(ValueError, match="requester cannot"):
        build_prediction_design_review(design, [self_decision], self_decision.decided_at)

    rejected_decision = decision(design, ApprovalDecisionKind.REJECT)
    rejected = build_prediction_design_review(
        design,
        [rejected_decision],
        rejected_decision.decided_at,
    )
    assert rejected.evaluation.status == ApprovalStatus.REJECTED
    with pytest.raises(ValueError, match="not approved"):
        authorize_prediction_design_execution(rejected, rejected_decision.decided_at)


def test_future_decisions_cannot_influence_an_earlier_evaluation(tmp_path: Path) -> None:
    design = proposal(tmp_path)
    decided = decision(design, ApprovalDecisionKind.APPROVE)

    with pytest.raises(ValueError, match="before it occurred"):
        build_prediction_design_review(
            design,
            [decided],
            design.approval_request.requested_at,
        )
