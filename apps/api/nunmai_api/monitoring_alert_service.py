"""Deterministic typed alerts and proposal-only retraining requests."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from nunmai_api.baseline_service import SERVICE_ACTOR_ID
from nunmai_contracts.governance import (
    ActorRole,
    ApprovalKind,
    ApprovalPolicySnapshot,
    ApprovalRequest,
    ApprovalRequirement,
    ResourceReference,
    ResourceType,
    contract_fingerprint,
)
from nunmai_contracts.identifiers import idempotent_id
from nunmai_contracts.monitoring import MonitoringReportManifest
from nunmai_contracts.monitoring_alert import (
    ALERT_METRIC_ORDER,
    MonitoringAlert,
    MonitoringAlertEvaluationManifest,
    MonitoringAlertMetric,
    RetrainingProposal,
)
from nunmai_contracts.prediction_design import PredictionDesignProposal


DEFAULT_ALERT_THRESHOLDS = {
    "psi": 0.2,
    "dataset_drift_share": 0.5,
    "prediction_positive_rate_delta": 0.1,
    "roc_auc_drop": 0.05,
    "pr_auc_drop": 0.05,
    "brier_score_increase": 0.05,
    "log_loss_increase": 0.1,
    "accuracy_drop": 0.05,
}


def _utc_now() -> datetime:
    return datetime.now(UTC)


class MonitoringAlertError(ValueError):
    def __init__(self, blockers: list[str]) -> None:
        self.blockers = blockers
        super().__init__("; ".join(blockers))


class MonitoringAlertService:
    version = "monitoring-alert-v1"

    def __init__(
        self,
        *,
        clock: Callable[[], datetime] = _utc_now,
        created_by: str = SERVICE_ACTOR_ID,
    ) -> None:
        self.clock = clock
        self.created_by = created_by

    def evaluate(
        self,
        *,
        report: MonitoringReportManifest,
        design: PredictionDesignProposal,
        requested_by: str,
        correlation_id: str,
        idempotency_key: str,
        retained: MonitoringAlertEvaluationManifest | None = None,
    ) -> MonitoringAlertEvaluationManifest:
        plan = design.plan
        report_sha256 = contract_fingerprint(report)
        if (
            design.organization_id != report.organization_id
            or design.project_id != report.project_id
            or plan.plan_id != report.plan_id
            or plan.organization_id != report.organization_id
            or plan.project_id != report.project_id
            or design.plan_sha256 != contract_fingerprint(plan)
        ):
            raise MonitoringAlertError(["monitoring_alert_lineage_mismatch"])
        if plan.monitoring.retraining_policy != "proposal_only":
            raise MonitoringAlertError(["retraining_policy_not_proposal_only"])

        thresholds = dict(DEFAULT_ALERT_THRESHOLDS)
        thresholds.update(plan.monitoring.alert_thresholds)
        if (
            report.input_drift.threshold != thresholds["psi"]
            or report.prediction_drift.threshold
            != thresholds["prediction_positive_rate_delta"]
        ):
            raise MonitoringAlertError(["monitoring_report_threshold_mismatch"])
        evaluation_id = idempotent_id(
            "ale",
            report.organization_id,
            report.project_id,
            report.monitoring_report_id,
            idempotency_key,
        )
        evaluated_at = retained.evaluated_at if retained is not None else self.clock()
        manifest = self._build(
            evaluation_id=evaluation_id,
            report=report,
            report_sha256=report_sha256,
            design=design,
            thresholds=thresholds,
            requested_by=requested_by,
            correlation_id=correlation_id,
            idempotency_key=idempotency_key,
            evaluated_at=evaluated_at,
        )
        if retained is not None:
            if retained != manifest:
                raise MonitoringAlertError(["monitoring_alert_idempotency_mismatch"])
            return retained
        return manifest

    def _build(
        self,
        *,
        evaluation_id: str,
        report: MonitoringReportManifest,
        report_sha256: str,
        design: PredictionDesignProposal,
        thresholds: dict[str, float],
        requested_by: str,
        correlation_id: str,
        idempotency_key: str,
        evaluated_at: datetime,
    ) -> MonitoringAlertEvaluationManifest:
        comparisons = {item.metric: item for item in report.performance.metrics}
        observed = {
            MonitoringAlertMetric.DATASET_DRIFT_SHARE: report.input_drift.drifted_feature_share,
            MonitoringAlertMetric.PREDICTION_POSITIVE_RATE_DELTA: report.prediction_drift.absolute_delta,
            MonitoringAlertMetric.ROC_AUC_DROP: max(-comparisons["roc_auc"].delta, 0),
            MonitoringAlertMetric.PR_AUC_DROP: max(-comparisons["pr_auc"].delta, 0),
            MonitoringAlertMetric.BRIER_SCORE_INCREASE: max(comparisons["brier_score"].delta, 0),
            MonitoringAlertMetric.LOG_LOSS_INCREASE: max(comparisons["log_loss"].delta, 0),
            MonitoringAlertMetric.ACCURACY_DROP: max(-comparisons["accuracy"].delta, 0),
        }
        alerts = [
            MonitoringAlert(
                alert_id=idempotent_id("alt", evaluation_id, metric.value),
                monitoring_report_id=report.monitoring_report_id,
                metric=metric,
                observed_value=observed[metric],
                threshold=thresholds[metric.value],
                severity=(
                    "critical"
                    if observed[metric] >= thresholds[metric.value] * 2
                    else "warning"
                ),
            )
            for metric in ALERT_METRIC_ORDER
            if observed[metric] >= thresholds[metric.value]
        ]
        proposal = self._proposal(
            evaluation_id=evaluation_id,
            report=report,
            report_sha256=report_sha256,
            design=design,
            alerts=alerts,
            requested_by=requested_by,
            correlation_id=correlation_id,
            evaluated_at=evaluated_at,
        ) if alerts else None
        return MonitoringAlertEvaluationManifest(
            evaluation_id=evaluation_id,
            organization_id=report.organization_id,
            project_id=report.project_id,
            monitoring_report_id=report.monitoring_report_id,
            monitoring_report_sha256=report_sha256,
            plan_id=report.plan_id,
            plan_sha256=design.plan_sha256,
            deployment_id=report.deployment_id,
            model_version_id=report.model_version_id,
            evaluated_thresholds=thresholds,
            alerts=alerts,
            retraining_proposal_sha256=(
                contract_fingerprint(proposal) if proposal is not None else None
            ),
            retraining_proposal=proposal,
            evaluated_at=evaluated_at,
            created_by=self.created_by,
            requested_by=requested_by,
            correlation_id=correlation_id,
            idempotency_key=idempotency_key,
        )

    def _proposal(
        self,
        *,
        evaluation_id: str,
        report: MonitoringReportManifest,
        report_sha256: str,
        design: PredictionDesignProposal,
        alerts: list[MonitoringAlert],
        requested_by: str,
        correlation_id: str,
        evaluated_at: datetime,
    ) -> RetrainingProposal:
        proposal_id = idempotent_id("rtp", evaluation_id, "proposal")
        approval = ApprovalRequest(
            approval_id=idempotent_id("apr", proposal_id, "review"),
            organization_id=report.organization_id,
            project_id=report.project_id,
            kind=ApprovalKind.RETRAINING_PROPOSAL,
            subject=ResourceReference(
                resource_type=ResourceType.RETRAINING_PROPOSAL,
                resource_id=proposal_id,
            ),
            evidence=[
                ResourceReference(
                    resource_type=ResourceType.MONITORING_WINDOW,
                    resource_id=report.monitoring_report_id,
                    evidence_sha256=report_sha256,
                ),
                ResourceReference(
                    resource_type=ResourceType.PIPELINE_PLAN,
                    resource_id=report.plan_id,
                    evidence_sha256=design.plan_sha256,
                ),
            ],
            policy=ApprovalPolicySnapshot(
                policy_version="retraining-proposal-v1",
                requirements=[
                    ApprovalRequirement(role=ActorRole.ML_REVIEWER, count=1)
                ],
                required_distinct_approvers=1,
                allow_requester_decision=False,
            ),
            requested_by=requested_by,
            requested_at=evaluated_at,
            expires_at=evaluated_at + timedelta(days=14),
            correlation_id=correlation_id,
            idempotency_key=f"retraining-proposal:{evaluation_id}",
        )
        return RetrainingProposal(
            proposal_id=proposal_id,
            organization_id=report.organization_id,
            project_id=report.project_id,
            monitoring_report_id=report.monitoring_report_id,
            monitoring_report_sha256=report_sha256,
            plan_id=report.plan_id,
            plan_sha256=design.plan_sha256,
            deployment_id=report.deployment_id,
            model_version_id=report.model_version_id,
            trigger_alert_ids=[item.alert_id for item in alerts],
            trigger_alert_sha256s=[contract_fingerprint(item) for item in alerts],
            approval_request_sha256=contract_fingerprint(approval),
            approval_request=approval,
            created_at=evaluated_at,
            created_by=self.created_by,
            requested_by=requested_by,
            correlation_id=correlation_id,
        )
