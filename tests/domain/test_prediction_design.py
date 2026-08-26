from pathlib import Path

import pytest

from nunmai_adapters.artifacts import LocalArtifactStore
from nunmai_api.csv_pipeline import CsvSnapshotProfileService
from nunmai_api.prediction_design_service import (
    PredictionDesignError,
    PredictionDesignPlanner,
)
from nunmai_contracts.governance import ApprovalKind, ActorRole
from nunmai_contracts.prediction_design import (
    ColumnDecisionKind,
    ColumnDecisionReason,
    PredictionDesignRequest,
)


ORGANIZATION_ID = "org_11111111-1111-4111-8111-111111111111"
PROJECT_ID = "prj_22222222-2222-4222-8222-222222222222"
ACTOR_ID = "usr_33333333-3333-4333-8333-333333333333"


def evidence(tmp_path: Path):
    rows = [
        "customer_id,as_of_date,amount,segment,constant,churned,cancellation_date,status_after_30d"
    ]
    for index in range(30):
        rows.append(
            f"C{index:03d},2026-01-{(index % 28) + 1:02d},{10 + index / 2},"
            f"{'smb' if index % 2 else 'enterprise'},same,"
            f"{'true' if index % 3 == 0 else 'false'},"
            f"2026-02-{(index % 28) + 1:02d},{'cancelled' if index % 3 == 0 else 'active'}"
        )
    return CsvSnapshotProfileService(LocalArtifactStore(tmp_path)).execute(
        organization_id=ORGANIZATION_ID,
        project_id=PROJECT_ID,
        actor_id=ACTOR_ID,
        correlation_id="corr-design-evidence",
        idempotency_key="design-evidence-0001",
        display_name="design.csv",
        content=("\n".join(rows) + "\n").encode(),
    )


def request(dataset_version_id: str) -> PredictionDesignRequest:
    return PredictionDesignRequest(
        dataset_version_id=dataset_version_id,
        target="churned",
        positive_class=True,
        entity_keys=["customer_id"],
        as_of_column="as_of_date",
        column_availability=[
            {"column_name": "amount", "availability": "at_prediction"},
            {"column_name": "segment", "availability": "at_prediction"},
            {"column_name": "constant", "availability": "at_prediction"},
        ],
        primary_metric="roc_auc",
        business_cost={"false_negative": 5.0, "false_positive": 1.0},
    )


def test_planner_builds_approval_ready_temporal_plan_and_excludes_leakage(
    tmp_path: Path,
) -> None:
    snapshot_profile = evidence(tmp_path)
    proposal = PredictionDesignPlanner().propose(
        evidence=snapshot_profile,
        request=request(snapshot_profile.snapshot.dataset_version_id),
        requested_by=ACTOR_ID,
        correlation_id="corr-design",
        idempotency_key="prediction-design-0001",
    )

    decisions = {item.column_name: item for item in proposal.decisions}
    assert decisions["amount"].decision == ColumnDecisionKind.FEATURE
    assert decisions["segment"].decision == ColumnDecisionKind.FEATURE
    assert decisions["constant"].reason == ColumnDecisionReason.CONSTANT
    assert decisions["cancellation_date"].decision == (
        ColumnDecisionKind.EXCLUDED_LEAKAGE_RISK
    )
    assert decisions["status_after_30d"].decision == (
        ColumnDecisionKind.EXCLUDED_LEAKAGE_RISK
    )
    assert {item.name for item in proposal.plan.features} == {"amount", "segment"}
    assert proposal.plan.split.strategy == "time"
    assert proposal.plan.split.grouping_keys == ["customer_id"]
    assert proposal.plan.objective.positive_class is True
    assert proposal.approval_request.kind == ApprovalKind.PREDICTION_DESIGN
    assert proposal.approval_request.policy.requirements[0].role == ActorRole.ML_REVIEWER
    assert proposal.approval_request.policy.allow_requester_decision is False
    assert proposal.approval_request.subject.evidence_sha256 == proposal.plan_sha256


def test_planner_fails_closed_when_feature_availability_is_unknown(tmp_path: Path) -> None:
    snapshot_profile = evidence(tmp_path)
    payload = request(snapshot_profile.snapshot.dataset_version_id).model_dump()
    payload["column_availability"] = [
        {"column_name": "amount", "availability": "unknown"},
        {"column_name": "segment", "availability": "at_prediction"},
        {"column_name": "constant", "availability": "at_prediction"},
    ]

    with pytest.raises(
        PredictionDesignError,
        match="availability_confirmation_required:amount",
    ):
        PredictionDesignPlanner().propose(
            evidence=snapshot_profile,
            request=PredictionDesignRequest.model_validate(payload),
            requested_by=ACTOR_ID,
            correlation_id="corr-design",
            idempotency_key="prediction-design-0002",
        )


def test_planner_rejects_non_binary_or_wrong_positive_class(tmp_path: Path) -> None:
    snapshot_profile = evidence(tmp_path)
    payload = request(snapshot_profile.snapshot.dataset_version_id).model_dump()
    payload["positive_class"] = "yes"

    with pytest.raises(PredictionDesignError, match="positive_class_type_mismatch"):
        PredictionDesignPlanner().propose(
            evidence=snapshot_profile,
            request=PredictionDesignRequest.model_validate(payload),
            requested_by=ACTOR_ID,
            correlation_id="corr-design",
            idempotency_key="prediction-design-0003",
        )
