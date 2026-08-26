"""Deterministic binary-classification planner over immutable profile evidence."""

from datetime import timedelta
import re

from nunmai_contracts.governance import (
    ActorRole,
    ApprovalKind,
    ApprovalPolicySnapshot,
    ApprovalRequest,
    ApprovalRequirement,
    ResourceReference,
    ResourceType,
)
from nunmai_contracts.identifiers import idempotent_id
from nunmai_contracts.pipeline_plan import (
    DeploymentSpec,
    EvaluationSpec,
    FeatureDefinition,
    MonitoringSpec,
    Objective,
    OperatorKind,
    PipelinePlan,
    PreparationOperator,
    QualityExpectation,
    Snapshot,
    Split,
    SplitStrategy,
    TaskType,
    TrainingSpec,
)
from nunmai_contracts.prediction_design import (
    ColumnDecision,
    ColumnDecisionKind,
    ColumnDecisionReason,
    FeatureAvailability,
    PredictionDesignProposal,
    PredictionDesignRequest,
)
from nunmai_contracts.profile import ColumnProfile, SnapshotProfileResult
from nunmai_contracts.source_snapshot import LogicalType, contract_fingerprint


SUSPICIOUS_POST_OUTCOME = re.compile(
    r"(?:^|_)(?:after|future|outcome|refund|refunded|cancellation|cancelled|post)(?:_|$)",
    re.IGNORECASE,
)
SUPPORTED_FEATURE_TYPES = {
    LogicalType.BOOLEAN,
    LogicalType.INTEGER,
    LogicalType.NUMBER,
    LogicalType.STRING,
    LogicalType.DATE,
    LogicalType.DATETIME,
}


class PredictionDesignError(ValueError):
    def __init__(self, blockers: list[str]) -> None:
        self.blockers = sorted(set(blockers))
        super().__init__("; ".join(self.blockers))


def _target_error(column: ColumnProfile, positive_class: object) -> list[str]:
    errors: list[str] = []
    if column.null_count:
        errors.append(f"target_has_nulls:{column.name}")
    if column.distinct_count != 2:
        errors.append(f"target_is_not_binary:{column.name}")
    compatible = (
        (column.logical_type == LogicalType.BOOLEAN and isinstance(positive_class, bool))
        or (
            column.logical_type == LogicalType.INTEGER
            and isinstance(positive_class, int)
            and not isinstance(positive_class, bool)
        )
        or (column.logical_type == LogicalType.STRING and isinstance(positive_class, str))
    )
    if not compatible:
        errors.append(f"positive_class_type_mismatch:{column.name}")
    return errors


def _profile_policy_reason(column: ColumnProfile) -> ColumnDecisionReason | None:
    if column.constant:
        return ColumnDecisionReason.CONSTANT
    if column.null_fraction >= 0.95:
        return ColumnDecisionReason.EXCESSIVE_MISSINGNESS
    identifier_name = re.search(r"(?:^|_)(?:id|key)(?:_|$)", column.name, re.IGNORECASE)
    if column.potential_identifier and (
        column.logical_type == LogicalType.STRING or identifier_name is not None
    ):
        return ColumnDecisionReason.POTENTIAL_IDENTIFIER
    if column.logical_type not in SUPPORTED_FEATURE_TYPES:
        return ColumnDecisionReason.UNSUPPORTED_TYPE
    return None


def _preparation(features: list[ColumnProfile]) -> list[PreparationOperator]:
    steps: list[PreparationOperator] = []
    for column in features:
        if column.null_count:
            strategy = (
                "median"
                if column.logical_type in {LogicalType.INTEGER, LogicalType.NUMBER}
                else "most_frequent"
            )
            steps.append(
                PreparationOperator(
                    step_id=f"step_impute_{column.ordinal:04d}",
                    kind=OperatorKind.IMPUTE,
                    inputs=[column.name],
                    outputs=[column.name],
                    parameters={"strategy": strategy},
                    reversible=True,
                    expected_row_impact="none",
                )
            )
        if column.logical_type in {
            LogicalType.STRING,
            LogicalType.BOOLEAN,
            LogicalType.DATE,
            LogicalType.DATETIME,
        }:
            encoding = (
                "one_hot"
                if column.logical_type == LogicalType.STRING
                else "ordinal"
            )
            steps.append(
                PreparationOperator(
                    step_id=f"step_encode_{column.ordinal:04d}",
                    kind=OperatorKind.ENCODE,
                    inputs=[column.name],
                    outputs=[column.name],
                    parameters={"strategy": encoding},
                    reversible=True,
                    expected_row_impact="none",
                )
            )
    return steps


class PredictionDesignPlanner:
    version = "binary-classification-planner-v1"

    def propose(
        self,
        *,
        evidence: SnapshotProfileResult,
        request: PredictionDesignRequest,
        requested_by: str,
        correlation_id: str,
        idempotency_key: str,
    ) -> PredictionDesignProposal:
        profile = evidence.profile
        if request.dataset_version_id != evidence.snapshot.dataset_version_id:
            raise PredictionDesignError(["dataset_version_does_not_match_profile"])
        columns = {column.name: column for column in profile.columns}
        references = {
            request.target,
            *request.entity_keys,
            *request.explicit_exclusions,
            *(item.column_name for item in request.column_availability),
        }
        if request.as_of_column is not None:
            references.add(request.as_of_column)
        missing = sorted(references.difference(columns))
        if missing:
            raise PredictionDesignError(
                [f"column_not_found:{column}" for column in missing]
            )

        blockers = _target_error(columns[request.target], request.positive_class)
        if profile.row_count < 20:
            blockers.append("insufficient_rows_for_design:minimum_20")
        for entity in request.entity_keys:
            if columns[entity].null_count:
                blockers.append(f"entity_key_has_nulls:{entity}")
        if request.as_of_column is not None and columns[
            request.as_of_column
        ].logical_type not in {LogicalType.DATE, LogicalType.DATETIME}:
            blockers.append(f"as_of_column_is_not_temporal:{request.as_of_column}")

        availability = {
            item.column_name: item.availability for item in request.column_availability
        }
        decisions: list[ColumnDecision] = []
        selected_features: list[ColumnProfile] = []
        for column in profile.columns:
            if column.name == request.target:
                decisions.append(
                    ColumnDecision(
                        column_name=column.name,
                        decision=ColumnDecisionKind.TARGET,
                        reason=ColumnDecisionReason.USER_SELECTED_TARGET,
                        point_in_time_safe=False,
                    )
                )
                continue
            if column.name in request.entity_keys:
                decisions.append(
                    ColumnDecision(
                        column_name=column.name,
                        decision=ColumnDecisionKind.ENTITY_KEY,
                        reason=ColumnDecisionReason.USER_SELECTED_ENTITY,
                        point_in_time_safe=True,
                    )
                )
                continue
            if column.name == request.as_of_column:
                decisions.append(
                    ColumnDecision(
                        column_name=column.name,
                        decision=ColumnDecisionKind.AS_OF,
                        reason=ColumnDecisionReason.USER_SELECTED_AS_OF,
                        point_in_time_safe=True,
                    )
                )
                continue
            if column.name in request.explicit_exclusions:
                decisions.append(
                    ColumnDecision(
                        column_name=column.name,
                        decision=ColumnDecisionKind.EXCLUDED_USER,
                        reason=ColumnDecisionReason.USER_EXCLUDED,
                        point_in_time_safe=False,
                    )
                )
                continue
            if SUSPICIOUS_POST_OUTCOME.search(column.name):
                decisions.append(
                    ColumnDecision(
                        column_name=column.name,
                        decision=ColumnDecisionKind.EXCLUDED_LEAKAGE_RISK,
                        reason=ColumnDecisionReason.SUSPICIOUS_POST_OUTCOME_NAME,
                        point_in_time_safe=False,
                    )
                )
                continue
            declared = availability.get(column.name)
            if declared is None or declared == FeatureAvailability.UNKNOWN:
                blockers.append(f"availability_confirmation_required:{column.name}")
                continue
            if declared == FeatureAvailability.POST_OUTCOME:
                decisions.append(
                    ColumnDecision(
                        column_name=column.name,
                        decision=ColumnDecisionKind.EXCLUDED_POST_OUTCOME,
                        reason=ColumnDecisionReason.DECLARED_POST_OUTCOME,
                        point_in_time_safe=False,
                    )
                )
                continue
            policy_reason = _profile_policy_reason(column)
            if policy_reason is not None:
                decisions.append(
                    ColumnDecision(
                        column_name=column.name,
                        decision=ColumnDecisionKind.EXCLUDED_PROFILE_POLICY,
                        reason=policy_reason,
                        point_in_time_safe=False,
                    )
                )
                continue
            decisions.append(
                ColumnDecision(
                    column_name=column.name,
                    decision=ColumnDecisionKind.FEATURE,
                    reason=ColumnDecisionReason.CONFIRMED_AT_PREDICTION,
                    point_in_time_safe=True,
                )
            )
            selected_features.append(column)

        if not selected_features:
            blockers.append("no_safe_features_remain")
        if blockers:
            raise PredictionDesignError(blockers)

        request_sha256 = contract_fingerprint(request)
        plan_id = idempotent_id(
            "pln",
            evidence.snapshot.organization_id,
            evidence.snapshot.project_id,
            evidence.snapshot.dataset_version_id,
            request_sha256,
            idempotency_key,
        )
        temporal = request.as_of_column is not None
        feature_definitions = [
            FeatureDefinition(
                name=column.name,
                source_columns=[column.name],
                availability_column=request.as_of_column,
                encoding=(
                    "one_hot"
                    if column.logical_type == LogicalType.STRING
                    else "ordinal"
                    if column.logical_type
                    in {
                        LogicalType.BOOLEAN,
                        LogicalType.DATE,
                        LogicalType.DATETIME,
                    }
                    else None
                ),
                point_in_time_safe=True,
            )
            for column in selected_features
        ]
        plan = PipelinePlan(
            plan_id=plan_id,
            organization_id=evidence.snapshot.organization_id,
            project_id=evidence.snapshot.project_id,
            objective=Objective(
                task_type=TaskType.BINARY_CLASSIFICATION,
                entity_keys=request.entity_keys,
                target=request.target,
                positive_class=request.positive_class,
                as_of_column=request.as_of_column,
                business_cost=request.business_cost,
            ),
            snapshot=Snapshot(
                dataset_version_id=evidence.snapshot.dataset_version_id,
                selected_assets=[asset.asset_id for asset in evidence.snapshot.assets],
                row_count=evidence.snapshot.total_row_count,
                column_count=profile.column_count,
            ),
            split=Split(
                strategy=SplitStrategy.TIME if temporal else SplitStrategy.STRATIFIED,
                validation_fraction=0.15,
                test_fraction=0.15,
                grouping_keys=request.entity_keys if temporal else [],
                random_seed=42,
                leakage_embargo_days=1 if temporal else 0,
            ),
            preparation=_preparation(selected_features),
            quality=[
                QualityExpectation(
                    expectation="target_not_null",
                    columns=[request.target],
                    severity="error",
                    failure_behavior="block",
                    parameters={"max_null_fraction": 0.0},
                ),
                QualityExpectation(
                    expectation="target_binary_cardinality",
                    columns=[request.target],
                    severity="error",
                    failure_behavior="block",
                    parameters={"expected_distinct_count": 2},
                ),
                QualityExpectation(
                    expectation="entity_keys_not_null",
                    columns=request.entity_keys,
                    severity="error",
                    failure_behavior="block",
                    parameters={"max_null_fraction": 0.0},
                ),
            ],
            features=feature_definitions,
            training=TrainingSpec(
                baseline="logistic",
                candidate_families=["autogluon_tabular"],
                time_budget_seconds=3600,
                primary_metric=request.primary_metric,
                secondary_metrics=[
                    metric
                    for metric in ("roc_auc", "pr_auc", "brier_score")
                    if metric != request.primary_metric
                ],
                materiality_threshold=0.02,
            ),
            evaluation=EvaluationSpec(
                require_calibration=True,
                require_explanations=True,
                require_baseline_improvement=True,
                max_inference_latency_ms=300,
            ),
            deployment=DeploymentSpec(modes=["batch"]),
            monitoring=MonitoringSpec(
                reference_window="training_holdout",
                drift_metrics=["psi", "prediction_share"],
                label_join_keys=[
                    *request.entity_keys,
                    *([request.as_of_column] if request.as_of_column else []),
                ],
                alert_thresholds={
                    "psi": 0.2,
                    "dataset_drift_share": 0.5,
                    "prediction_positive_rate_delta": 0.1,
                    "roc_auc_drop": 0.05,
                    "pr_auc_drop": 0.05,
                    "brier_score_increase": 0.05,
                    "log_loss_increase": 0.1,
                    "accuracy_drop": 0.05,
                },
                retraining_policy="proposal_only",
            ),
        )
        plan_sha256 = contract_fingerprint(plan)
        profile_sha256 = contract_fingerprint(profile)
        approval = ApprovalRequest(
            approval_id=idempotent_id("apr", plan_id, "prediction-design"),
            organization_id=plan.organization_id,
            project_id=plan.project_id,
            kind=ApprovalKind.PREDICTION_DESIGN,
            subject=ResourceReference(
                resource_type=ResourceType.PIPELINE_PLAN,
                resource_id=plan.plan_id,
                evidence_sha256=plan_sha256,
            ),
            evidence=[
                ResourceReference(
                    resource_type=ResourceType.DATASET_VERSION,
                    resource_id=evidence.snapshot.dataset_version_id,
                    evidence_sha256=contract_fingerprint(evidence.snapshot),
                ),
                ResourceReference(
                    resource_type=ResourceType.PROFILE,
                    resource_id=profile.profile_id,
                    evidence_sha256=profile_sha256,
                ),
            ],
            policy=ApprovalPolicySnapshot(
                policy_version="prediction-design-approval-v1",
                requirements=[
                    ApprovalRequirement(role=ActorRole.ML_REVIEWER, count=1)
                ],
                required_distinct_approvers=1,
                allow_requester_decision=False,
            ),
            requested_by=requested_by,
            requested_at=profile.created_at,
            expires_at=profile.created_at + timedelta(days=30),
            correlation_id=correlation_id,
            idempotency_key=f"prediction-design:{idempotency_key}",
        )
        return PredictionDesignProposal(
            organization_id=plan.organization_id,
            project_id=plan.project_id,
            dataset_version_id=evidence.snapshot.dataset_version_id,
            profile_id=profile.profile_id,
            request_fingerprint=request_sha256,
            profile_sha256=profile_sha256,
            plan_sha256=plan_sha256,
            approval_request_sha256=contract_fingerprint(approval),
            decisions=decisions,
            plan=plan,
            approval_request=approval,
        )
