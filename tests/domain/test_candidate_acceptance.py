from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from nunmai_api.baseline_service import LogisticBaselineService
from nunmai_api.candidate_service import AutoGluonCandidateService
from nunmai_contracts.candidate_acceptance import (
    build_candidate_acceptance_review,
    create_candidate_acceptance_transition,
)
from nunmai_contracts.governance import (
    ActorRole,
    ApprovalDecision,
    ApprovalDecisionKind,
    ApprovalStatus,
    ModelVersionState,
    contract_fingerprint,
)
from tests.domain.test_baseline import baseline_inputs
from tests.domain.test_candidate import FakeCandidateTrainer


def nominated_candidate(tmp_path: Path):
    store, _, design_review, prepared, authorized_at = baseline_inputs(tmp_path)
    baseline = LogisticBaselineService(
        store,
        clock=lambda: authorized_at + timedelta(seconds=1),
    ).execute(
        review=design_review,
        prepared=prepared,
        authorized_at=authorized_at,
    )
    candidate = AutoGluonCandidateService(
        store,
        FakeCandidateTrainer(),
        clock=lambda: authorized_at + timedelta(seconds=2),
    ).execute(
        review=design_review,
        prepared=prepared,
        baseline=baseline,
        authorized_at=authorized_at,
        correlation_id="corr-candidate-acceptance",
    )
    return candidate


def reviewer_decision(candidate, kind: ApprovalDecisionKind) -> ApprovalDecision:
    assert candidate.approval_request is not None
    assert candidate.approval_request_sha256 is not None
    return ApprovalDecision(
        decision_id="apd_77777777-7777-4777-8777-777777777777",
        approval_id=candidate.approval_request.approval_id,
        organization_id=candidate.organization_id,
        project_id=candidate.project_id,
        decision=kind,
        decided_by="usr_88888888-8888-4888-8888-888888888888",
        actor_roles=[ActorRole.ML_REVIEWER],
        decided_at=candidate.created_at + timedelta(minutes=1),
        rationale="Reviewed the immutable candidate model card and evaluation evidence.",
        request_fingerprint=candidate.approval_request_sha256,
        correlation_id="corr-candidate-review",
    )


@pytest.mark.parametrize(
    ("decision_kind", "expected_state", "expected_status"),
    [
        (ApprovalDecisionKind.APPROVE, ModelVersionState.ACCEPTED, ApprovalStatus.APPROVED),
        (ApprovalDecisionKind.REJECT, ModelVersionState.REJECTED, ApprovalStatus.REJECTED),
    ],
)
def test_terminal_candidate_review_is_derived_from_exact_immutable_evidence(
    tmp_path: Path,
    decision_kind: ApprovalDecisionKind,
    expected_state: ModelVersionState,
    expected_status: ApprovalStatus,
) -> None:
    candidate = nominated_candidate(tmp_path)
    decision = reviewer_decision(candidate, decision_kind)
    transition = create_candidate_acceptance_transition(
        transition_id="mst_99999999-9999-4999-8999-999999999999",
        candidate=candidate,
        decisions=[decision],
        triggering_decision=decision,
    )
    review = build_candidate_acceptance_review(
        candidate=candidate,
        decisions=[decision],
        model_state=expected_state,
        transition=transition,
        evaluated_at=decision.decided_at,
    )

    assert review.model_state == expected_state
    assert review.evaluation.status == expected_status
    assert transition.to_state == expected_state
    assert transition.candidate_manifest_sha256 == contract_fingerprint(candidate)
    assert transition.triggering_decision_id == decision.decision_id

    tampered = transition.model_copy(
        update={"candidate_manifest_sha256": "f" * 64}
    )
    with pytest.raises(ValidationError, match="lineage does not match"):
        type(review).model_validate(
            review.model_copy(update={"transition": tampered}).model_dump()
        )


def test_expired_undecided_candidate_stays_candidate_and_cannot_fake_terminal_state(
    tmp_path: Path,
) -> None:
    candidate = nominated_candidate(tmp_path)
    assert candidate.approval_request is not None
    review = build_candidate_acceptance_review(
        candidate=candidate,
        decisions=[],
        model_state=ModelVersionState.CANDIDATE,
        transition=None,
        evaluated_at=candidate.approval_request.expires_at,
    )
    assert review.evaluation.status == ApprovalStatus.EXPIRED

    with pytest.raises(ValidationError, match="requires transition evidence"):
        type(review).model_validate(
            review.model_copy(
                update={"model_state": ModelVersionState.ACCEPTED}
            ).model_dump()
        )
