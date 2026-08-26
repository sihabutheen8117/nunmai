import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from nunmai_contracts.governance import (
    ApprovalDecision,
    ApprovalEvaluation,
    ApprovalKind,
    ApprovalRequest,
    ApprovalStatus,
    AuditAction,
    AuditEventContract,
    AuditOutcome,
    ChampionPromotionCommand,
    ModelStateAction,
    ModelVersionState,
    ResourceType,
    audit_payload_fingerprint,
    authorize_champion_change,
    authorize_model_state_transition,
    contract_fingerprint,
    evaluate_approval,
    transition_model_state,
)


EXAMPLES = Path("contracts/examples")


def approval_request() -> ApprovalRequest:
    payload = json.loads(
        (EXAMPLES / "approval-request.valid.json").read_text(encoding="utf-8")
    )
    return ApprovalRequest.model_validate(payload)


def test_governance_contract_examples_are_valid() -> None:
    audit = AuditEventContract.model_validate_json(
        (EXAMPLES / "audit-event.valid.json").read_text(encoding="utf-8")
    )
    promotion = ChampionPromotionCommand.model_validate_json(
        (EXAMPLES / "champion-promotion-command.valid.json").read_text(encoding="utf-8")
    )

    assert audit.action == AuditAction.CHAMPION_PROMOTED
    assert promotion.approval_request_fingerprint == contract_fingerprint(
        approval_request()
    )


def decision(
    request: ApprovalRequest,
    *,
    suffix: str,
    role: str,
    kind: str = "approve",
    decided_at: str = "2026-08-24T07:00:00Z",
) -> ApprovalDecision:
    return ApprovalDecision.model_validate(
        {
            "decision_id": f"apd_{suffix * 8}-{suffix * 4}-4{suffix * 3}-8{suffix * 3}-{suffix * 12}",
            "approval_id": request.approval_id,
            "organization_id": request.organization_id,
            "project_id": request.project_id,
            "decision": kind,
            "decided_by": f"usr_{suffix * 8}-{suffix * 4}-4{suffix * 3}-8{suffix * 3}-{suffix * 12}",
            "actor_roles": [role],
            "decided_at": decided_at,
            "rationale": "Reviewed the immutable evidence and policy gates.",
            "request_fingerprint": contract_fingerprint(request),
            "correlation_id": f"corr_decision_{suffix}",
        }
    )


def test_approval_requires_distinct_qualified_roles() -> None:
    request = approval_request()
    release = decision(request, suffix="7", role="release_approver")

    pending = evaluate_approval(
        request,
        [release],
        datetime(2026, 8, 24, 7, 30, tzinfo=UTC),
    )
    operations = decision(
        request,
        suffix="8",
        role="operations_approver",
        decided_at="2026-08-24T08:00:00Z",
    )
    approved = evaluate_approval(
        request,
        [release, operations],
        datetime(2026, 8, 24, 8, 30, tzinfo=UTC),
    )

    assert pending.status == ApprovalStatus.PENDING
    assert pending.unsatisfied_roles == ["operations_approver"]
    assert pending.remaining_distinct_approvers == 1
    assert approved.status == ApprovalStatus.APPROVED
    assert approved.remaining_distinct_approvers == 0


def test_qualified_rejection_is_terminal_and_expiry_is_derived() -> None:
    request = approval_request()
    rejected = decision(
        request,
        suffix="7",
        role="release_approver",
        kind="reject",
    )

    evaluation = evaluate_approval(
        request,
        [rejected],
        datetime(2026, 8, 24, 7, 30, tzinfo=UTC),
    )
    expired = evaluate_approval(
        request,
        [],
        datetime(2026, 8, 25, 6, 0, tzinfo=UTC),
    )

    assert evaluation.status == ApprovalStatus.REJECTED
    assert expired.status == ApprovalStatus.EXPIRED


def test_requester_cannot_self_approve_and_actor_cannot_decide_twice() -> None:
    request = approval_request()
    self_decision = decision(request, suffix="6", role="release_approver")

    with pytest.raises(ValueError, match="requester cannot decide"):
        evaluate_approval(
            request,
            [self_decision],
            datetime(2026, 8, 24, 7, 30, tzinfo=UTC),
        )

    repeated = decision(request, suffix="7", role="operations_approver")
    first = decision(request, suffix="7", role="release_approver")
    with pytest.raises(ValueError, match="only once"):
        evaluate_approval(
            request,
            [first, repeated],
            datetime(2026, 8, 24, 7, 30, tzinfo=UTC),
        )


def test_approval_kind_rejects_wrong_subject_type() -> None:
    payload = approval_request().model_dump(mode="json")
    payload["kind"] = "data_use"

    with pytest.raises(ValidationError, match="does not support this subject"):
        ApprovalRequest.model_validate(payload)


def test_model_state_machine_rejects_skipped_or_terminal_transitions() -> None:
    assert (
        transition_model_state(ModelVersionState.REGISTERED, ModelStateAction.NOMINATE)
        == ModelVersionState.CANDIDATE
    )
    assert (
        transition_model_state(ModelVersionState.CANDIDATE, ModelStateAction.ACCEPT)
        == ModelVersionState.ACCEPTED
    )
    with pytest.raises(ValueError, match="invalid model transition"):
        transition_model_state(ModelVersionState.REGISTERED, ModelStateAction.ACCEPT)
    with pytest.raises(ValueError, match="invalid model transition"):
        transition_model_state(ModelVersionState.ARCHIVED, ModelStateAction.NOMINATE)


def test_candidate_acceptance_requires_matching_approved_request() -> None:
    request_payload = approval_request().model_dump(mode="json")
    request_payload["kind"] = ApprovalKind.CANDIDATE_ACCEPTANCE
    request_payload["policy"]["requirements"] = [
        {"role": "ml_reviewer", "count": 1}
    ]
    request_payload["policy"]["required_distinct_approvers"] = 1
    request = ApprovalRequest.model_validate(request_payload)
    review = decision(request, suffix="7", role="ml_reviewer")
    approval = evaluate_approval(
        request,
        [review],
        datetime(2026, 8, 24, 7, 30, tzinfo=UTC),
    )

    assert (
        authorize_model_state_transition(
            model_version_id=request.subject.resource_id,
            current=ModelVersionState.CANDIDATE,
            action=ModelStateAction.ACCEPT,
            approval_request=request,
            approval=approval,
        )
        == ModelVersionState.ACCEPTED
    )
    with pytest.raises(ValueError, match="required approval outcome"):
        authorize_model_state_transition(
            model_version_id="mdl_99999999-9999-4999-8999-999999999999",
            current=ModelVersionState.CANDIDATE,
            action=ModelStateAction.ACCEPT,
            approval_request=request,
            approval=approval,
        )


def approved_promotion() -> tuple[ApprovalRequest, ApprovalEvaluation]:
    request = approval_request()
    approval = evaluate_approval(
        request,
        [
            decision(request, suffix="7", role="release_approver"),
            decision(
                request,
                suffix="8",
                role="operations_approver",
                decided_at="2026-08-24T08:00:00Z",
            ),
        ],
        datetime(2026, 8, 24, 8, 30, tzinfo=UTC),
    )
    return request, approval


def promotion_command(request: ApprovalRequest) -> ChampionPromotionCommand:
    return ChampionPromotionCommand.model_validate(
        {
            "promotion_id": "pmt_99999999-9999-4999-8999-999999999999",
            "organization_id": request.organization_id,
            "project_id": request.project_id,
            "action": "promote",
            "target_model_version_id": request.subject.resource_id,
            "target_model_state": "accepted",
            "expected_current_champion_id": "mdl_aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            "approval_id": request.approval_id,
            "approval_request_fingerprint": contract_fingerprint(request),
            "gates": {
                "evaluation_passed": True,
                "signature_passed": True,
                "smoke_test_passed": True,
                "rollback_pointer_retained": True,
                "evidence": request.evidence,
            },
            "requested_by": request.requested_by,
            "requested_at": "2026-08-24T09:00:00Z",
            "correlation_id": "corr_champion_promote",
            "idempotency_key": "champion-promote-0001",
        }
    )


def test_champion_change_requires_approved_request_and_all_gates() -> None:
    request, approval = approved_promotion()
    command = promotion_command(request)

    change = authorize_champion_change(command, request, approval)
    assert change.champion_model_version_id == request.subject.resource_id
    assert change.previous_model_version_id == command.expected_current_champion_id

    failed_gate = command.model_copy(
        update={"gates": command.gates.model_copy(update={"smoke_test_passed": False})}
    )
    with pytest.raises(ValueError, match="all production promotion gates"):
        authorize_champion_change(failed_gate, request, approval)


def test_audit_payload_hash_is_deterministic_and_tamper_evident() -> None:
    occurred_at = datetime(2026, 8, 24, 9, 0, tzinfo=UTC)
    arguments = {
        "event_id": "aud_99999999-9999-4999-8999-999999999999",
        "organization_id": "org_11111111-1111-4111-8111-111111111111",
        "actor_id": "usr_66666666-6666-4666-8666-666666666666",
        "action": AuditAction.CHAMPION_PROMOTED,
        "resource_type": ResourceType.MODEL_VERSION,
        "resource_id": "mdl_44444444-4444-4444-8444-444444444444",
        "resource_evidence_sha256": "a" * 64,
        "outcome": AuditOutcome.SUCCESS,
        "occurred_at": occurred_at,
        "correlation_id": "corr_audit_promotion",
        "policy_version": "promotion-policy-v1",
    }
    fingerprint = audit_payload_fingerprint(**arguments)
    event = AuditEventContract(
        id=arguments["event_id"],
        organization_id=arguments["organization_id"],
        actor_id=arguments["actor_id"],
        action=arguments["action"],
        resource_type=arguments["resource_type"],
        resource_id=arguments["resource_id"],
        resource_evidence_sha256=arguments["resource_evidence_sha256"],
        outcome=arguments["outcome"],
        occurred_at=occurred_at,
        correlation_id=arguments["correlation_id"],
        policy_version=arguments["policy_version"],
        payload_sha256=fingerprint,
    )
    assert event.payload_sha256 == audit_payload_fingerprint(**arguments)

    with pytest.raises(ValidationError, match="does not match"):
        event.model_copy(update={"correlation_id": "tampered"}).model_validate(
            event.model_copy(update={"correlation_id": "tampered"}).model_dump()
        )
