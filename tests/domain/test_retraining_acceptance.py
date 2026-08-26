from datetime import UTC, datetime, timedelta

import pytest

from nunmai_api.retraining_acceptance_service import (
    RetrainingAcceptanceError,
    RetrainingAcceptanceService,
)
from nunmai_contracts.candidate import (
    CandidateFeatureImportance,
    CandidateResourceBudget,
    CandidateResourceUsage,
)
from nunmai_contracts.governance import (
    ActorRole,
    ApprovalDecision,
    ModelVersionState,
    contract_fingerprint,
)
from nunmai_contracts.identifiers import idempotent_id
from nunmai_contracts.retraining_acceptance import (
    RetrainedChallengerNominationRequest,
    build_retrained_candidate_acceptance_review,
    create_retrained_candidate_acceptance_transition,
)
from nunmai_contracts.retraining_execution import (
    RetrainingCandidateComparisonManifest,
    RetrainingComparisonArtifact,
    RetrainingComparisonOutcome,
    RetrainingExecutionAuthorization,
    SharedWindowModelMetrics,
    retraining_comparison_artifact_prefix,
)
from nunmai_contracts.retraining_review import (
    RetrainingCandidateComparisonRequirements,
)


T0 = datetime(2026, 8, 25, 10, 0, tzinfo=UTC)
ORG = "org_11111111-1111-4111-8111-111111111111"
PROJECT = "prj_11111111-1111-4111-8111-111111111111"
PROPOSAL = "rtp_11111111-1111-4111-8111-111111111111"
PLAN = "pln_11111111-1111-4111-8111-111111111111"
PREPARATION = "run_11111111-1111-4111-8111-111111111112"
WINDOW = "mon_11111111-1111-4111-8111-111111111111"
DEPLOYMENT = "dep_11111111-1111-4111-8111-111111111111"
INCUMBENT = "mdl_11111111-1111-4111-8111-111111111111"
OPS = "usr_66666666-6666-4666-8666-666666666666"
REVIEWER = "usr_77777777-7777-4777-8777-777777777777"
SERVICE = "svc_00000000-0000-4000-8000-000000000003"
SHA = "a" * 64


def passing_comparison() -> RetrainingCandidateComparisonManifest:
    requirements = RetrainingCandidateComparisonRequirements(
        comparison_plan_id="rcp_11111111-1111-4111-8111-111111111111",
        proposal_id=PROPOSAL,
        proposal_sha256="b" * 64,
        organization_id=ORG,
        project_id=PROJECT,
        plan_id=PLAN,
        plan_sha256="c" * 64,
        objective_sha256="d" * 64,
        comparison_window_id=WINDOW,
        comparison_window_sha256="e" * 64,
        incumbent_deployment_id=DEPLOYMENT,
        incumbent_model_version_id=INCUMBENT,
        primary_metric="roc_auc",
        required_metrics=["roc_auc", "brier_score"],
        required_materiality_threshold=0.1,
        minimum_labeled_row_count=10,
        minimum_label_coverage=1.0,
        maximum_inference_latency_ms=10,
        requires_baseline_improvement=True,
        requires_calibration=True,
        requires_explanations=True,
        created_at=T0,
        created_by=SERVICE,
    )
    authorization = RetrainingExecutionAuthorization(
        authorization_id="rta_11111111-1111-4111-8111-111111111111",
        execution_run_id="run_11111111-1111-4111-8111-111111111113",
        organization_id=ORG,
        project_id=PROJECT,
        proposal_id=PROPOSAL,
        proposal_sha256="b" * 64,
        comparison_plan_id=requirements.comparison_plan_id,
        comparison_requirements_sha256=contract_fingerprint(requirements),
        approval_id="apr_11111111-1111-4111-8111-111111111111",
        approval_request_sha256="f" * 64,
        approval_decision_ids=["apd_11111111-1111-4111-8111-111111111111"],
        approval_decision_sha256s=["1" * 64],
        plan_id=PLAN,
        plan_sha256="c" * 64,
        preparation_run_id=PREPARATION,
        prepared_manifest_sha256="2" * 64,
        comparison_window_id=WINDOW,
        comparison_window_sha256="e" * 64,
        prediction_batch_job_id="run_11111111-1111-4111-8111-111111111114",
        prediction_manifest_sha256="3" * 64,
        incumbent_deployment_id=DEPLOYMENT,
        incumbent_model_version_id=INCUMBENT,
        incumbent_package_sha256="4" * 64,
        label_batch_ids=["lbl_11111111-1111-4111-8111-111111111111"],
        label_manifest_sha256s=["5" * 64],
        requested_by=OPS,
        actor_roles=[ActorRole.OPERATIONS_APPROVER],
        rationale="Authorize one bounded shared-window comparison only.",
        requested_at=T0 + timedelta(minutes=1),
        correlation_id="corr-retrained-candidate",
        idempotency_key="retraining-comparison:test-0001",
    )
    incumbent_metrics = SharedWindowModelMetrics(
        row_count=10,
        positive_count=5,
        negative_count=5,
        threshold=0.5,
        roc_auc=0.6,
        pr_auc=0.6,
        brier_score=0.3,
        log_loss=0.7,
        accuracy=0.6,
        true_positive=3,
        false_positive=2,
        true_negative=3,
        false_negative=2,
        business_cost=4,
    )
    challenger_metrics = incumbent_metrics.model_copy(
        update={
            "roc_auc": 0.8,
            "pr_auc": 0.8,
            "brier_score": 0.2,
            "log_loss": 0.5,
            "accuracy": 0.8,
            "true_positive": 4,
            "false_positive": 1,
            "true_negative": 4,
            "false_negative": 1,
            "business_cost": 2,
        }
    )
    comparison_id = "rtc_11111111-1111-4111-8111-111111111111"
    prefix = retraining_comparison_artifact_prefix(
        ORG, PROJECT, PROPOSAL, comparison_id
    )
    return RetrainingCandidateComparisonManifest(
        comparison_id=comparison_id,
        challenger_id="chl_11111111-1111-4111-8111-111111111111",
        execution_run_id=authorization.execution_run_id,
        organization_id=ORG,
        project_id=PROJECT,
        proposal_id=PROPOSAL,
        authorization=authorization,
        authorization_sha256=contract_fingerprint(authorization),
        requirements=requirements,
        requirements_sha256=contract_fingerprint(requirements),
        plan_id=PLAN,
        plan_sha256="c" * 64,
        preparation_run_id=PREPARATION,
        prepared_manifest_sha256="2" * 64,
        comparison_window_id=WINDOW,
        comparison_window_sha256="e" * 64,
        prediction_manifest_sha256="3" * 64,
        incumbent_deployment_id=DEPLOYMENT,
        incumbent_model_version_id=INCUMBENT,
        incumbent_package_sha256="4" * 64,
        engine_version="1.4.0-test",
        selected_model_name="WeightedEnsemble_L2",
        selected_model_type="WeightedEnsembleModel",
        random_seed=42,
        resource_budget=CandidateResourceBudget(
            time_limit_seconds=60,
            cpu_count=2,
            memory_limit_gb=4,
            gpu_count=0,
            candidate_limit=5,
            max_estimated_cost_usd=1,
            cpu_hour_cost_usd=0.1,
            gpu_hour_cost_usd=0,
        ),
        resource_usage=CandidateResourceUsage(
            training_duration_seconds=10,
            validation_inference_latency_ms_per_row=2,
            trained_model_count=2,
            estimated_cost_usd=0.01,
            cost_budget_adhered=True,
            budget_adhered=True,
        ),
        selected_threshold=0.5,
        feature_importance=[
            CandidateFeatureImportance(feature="amount", importance=0.7)
        ],
        incumbent_metrics=incumbent_metrics,
        challenger_metrics=challenger_metrics,
        absolute_improvement=0.2,
        required_materiality_threshold=0.1,
        primary_metric_passed=True,
        calibration_passed=True,
        latency_passed=True,
        explanation_passed=True,
        outcome=RetrainingComparisonOutcome.COMPARISON_PASSED,
        outcome_reasons=["All frozen shared-window gates passed."],
        challenger_model_artifact=RetrainingComparisonArtifact(
            uri=f"{prefix}challenger-model.zip",
            media_type="application/zip",
            byte_size=100,
            sha256="6" * 64,
        ),
        shared_window_artifact=RetrainingComparisonArtifact(
            uri=f"{prefix}shared-window.parquet",
            media_type="application/vnd.apache.parquet",
            byte_size=200,
            sha256="7" * 64,
        ),
        manifest_uri=f"{prefix}manifest.json",
        authorized_at=authorization.requested_at,
        created_at=T0 + timedelta(minutes=2),
        created_by=SERVICE,
    )


def test_passing_comparison_can_be_nominated_and_independently_accepted() -> None:
    comparison = passing_comparison()
    service = RetrainingAcceptanceService(
        clock=lambda: T0 + timedelta(minutes=3)
    )
    request = RetrainedChallengerNominationRequest(
        actor_roles=[ActorRole.OPERATIONS_APPROVER],
        rationale="Nominate the passing challenger for independent ML review.",
    )
    candidate = service.nominate(
        comparison=comparison,
        request=request,
        requested_by=OPS,
        requested_at=T0 + timedelta(minutes=3),
        correlation_id=comparison.authorization.correlation_id,
        idempotency_key="retrained-candidate:test-0001",
    )
    assert candidate.model_state == ModelVersionState.CANDIDATE
    assert candidate.approval_request.requested_by == OPS
    assert candidate.candidate_acceptance_authorized is False
    assert candidate.packaging_authorized is False
    assert candidate.promotion_authorized is False
    assert candidate.traffic_authorized is False

    decision = ApprovalDecision(
        decision_id=idempotent_id(
            "apd", candidate.approval_request.approval_id, REVIEWER
        ),
        approval_id=candidate.approval_request.approval_id,
        organization_id=ORG,
        project_id=PROJECT,
        decision="approve",
        decided_by=REVIEWER,
        actor_roles=[ActorRole.ML_REVIEWER],
        decided_at=T0 + timedelta(minutes=4),
        rationale="The retained passing comparison supports candidate acceptance.",
        request_fingerprint=candidate.approval_request_sha256,
        correlation_id="corr-retrained-acceptance",
    )
    transition = create_retrained_candidate_acceptance_transition(
        transition_id=idempotent_id(
            "mst", candidate.model_version_id, candidate.approval_request.approval_id
        ),
        candidate=candidate,
        decisions=[decision],
        triggering_decision=decision,
    )
    review = build_retrained_candidate_acceptance_review(
        candidate=candidate,
        decisions=[decision],
        model_state=ModelVersionState.ACCEPTED,
        transition=transition,
        evaluated_at=decision.decided_at,
    )
    assert review.evaluation.status == "approved"
    assert review.model_state == ModelVersionState.ACCEPTED
    assert review.transition is not None
    assert review.transition.comparison_sha256 == contract_fingerprint(comparison)


def test_expiry_preserves_candidate_and_rejection_is_terminal() -> None:
    comparison = passing_comparison()
    candidate = RetrainingAcceptanceService(
        clock=lambda: T0 + timedelta(minutes=3)
    ).nominate(
        comparison=comparison,
        request=RetrainedChallengerNominationRequest(
            actor_roles=[ActorRole.OPERATIONS_APPROVER],
            rationale="Nominate the passing challenger for independent ML review.",
        ),
        requested_by=OPS,
        requested_at=T0 + timedelta(minutes=3),
        correlation_id="corr-retrained-expiry-rejection",
        idempotency_key="retrained-candidate:test-expiry-rejection",
    )

    expired = build_retrained_candidate_acceptance_review(
        candidate=candidate,
        decisions=[],
        model_state=ModelVersionState.CANDIDATE,
        transition=None,
        evaluated_at=candidate.approval_request.expires_at + timedelta(seconds=1),
    )
    assert expired.evaluation.status == "expired"
    assert expired.model_state == ModelVersionState.CANDIDATE
    assert expired.transition is None

    decision = ApprovalDecision(
        decision_id=idempotent_id(
            "apd", candidate.approval_request.approval_id, REVIEWER
        ),
        approval_id=candidate.approval_request.approval_id,
        organization_id=ORG,
        project_id=PROJECT,
        decision="reject",
        decided_by=REVIEWER,
        actor_roles=[ActorRole.ML_REVIEWER],
        decided_at=T0 + timedelta(minutes=4),
        rationale="The retained evidence does not justify accepting this challenger.",
        request_fingerprint=candidate.approval_request_sha256,
        correlation_id="corr-retrained-rejection",
    )
    transition = create_retrained_candidate_acceptance_transition(
        transition_id=idempotent_id(
            "mst", candidate.model_version_id, candidate.approval_request.approval_id
        ),
        candidate=candidate,
        decisions=[decision],
        triggering_decision=decision,
    )
    rejected = build_retrained_candidate_acceptance_review(
        candidate=candidate,
        decisions=[decision],
        model_state=ModelVersionState.REJECTED,
        transition=transition,
        evaluated_at=decision.decided_at,
    )
    assert rejected.evaluation.status == "rejected"
    assert rejected.model_state == ModelVersionState.REJECTED
    assert rejected.transition is not None
    assert rejected.transition.action == "reject"


def test_no_go_comparison_and_execution_reviewer_are_blocked() -> None:
    comparison = passing_comparison()
    request = RetrainedChallengerNominationRequest(
        actor_roles=[ActorRole.OPERATIONS_APPROVER],
        rationale="Attempt to nominate a challenger without valid authority.",
    )
    service = RetrainingAcceptanceService()
    with pytest.raises(
        RetrainingAcceptanceError,
        match="retrained_candidate_execution_authorizer_required",
    ):
        service.nominate(
            comparison=comparison,
            request=request,
            requested_by=REVIEWER,
            requested_at=T0 + timedelta(minutes=3),
            correlation_id="corr-blocked",
            idempotency_key="retrained-candidate:test-0002",
        )

    no_go = comparison.model_copy(
        update={"outcome": RetrainingComparisonOutcome.NO_GO}
    )
    with pytest.raises(
        RetrainingAcceptanceError,
        match="retrained_candidate_comparison_did_not_pass",
    ):
        service.nominate(
            comparison=no_go,
            request=request,
            requested_by=OPS,
            requested_at=T0 + timedelta(minutes=3),
            correlation_id="corr-blocked",
            idempotency_key="retrained-candidate:test-0003",
        )
