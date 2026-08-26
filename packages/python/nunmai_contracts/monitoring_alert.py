"""Typed monitoring alerts and proposal-only retraining evidence."""

from datetime import datetime
from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from nunmai_contracts.governance import (
    ActorRole,
    ApprovalKind,
    ApprovalRequest,
    ResourceType,
    contract_fingerprint,
)
from nunmai_contracts.source_snapshot import ID, SHA256


class StrictModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        allow_inf_nan=False,
    )


class MonitoringAlertMetric(StrEnum):
    DATASET_DRIFT_SHARE = "dataset_drift_share"
    PREDICTION_POSITIVE_RATE_DELTA = "prediction_positive_rate_delta"
    ROC_AUC_DROP = "roc_auc_drop"
    PR_AUC_DROP = "pr_auc_drop"
    BRIER_SCORE_INCREASE = "brier_score_increase"
    LOG_LOSS_INCREASE = "log_loss_increase"
    ACCURACY_DROP = "accuracy_drop"


ALERT_METRIC_ORDER = tuple(MonitoringAlertMetric)
ALERT_THRESHOLD_NAMES = {"psi", *(item.value for item in ALERT_METRIC_ORDER)}


class MonitoringAlert(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    alert_id: str = Field(pattern=rf"^alt_{ID}$")
    monitoring_report_id: str = Field(pattern=rf"^mon_{ID}$")
    metric: MonitoringAlertMetric
    observed_value: float = Field(ge=0)
    threshold: float = Field(gt=0, le=10)
    comparison: Literal[">="] = ">="
    severity: Literal["warning", "critical"]

    @model_validator(mode="after")
    def validate_alert(self) -> Self:
        if self.observed_value < self.threshold:
            raise ValueError("monitoring alerts require an exceeded threshold")
        expected = (
            "critical"
            if self.observed_value >= self.threshold * 2
            else "warning"
        )
        if self.severity != expected:
            raise ValueError("monitoring alert severity does not match its magnitude")
        return self


class RetrainingProposal(StrictModel):
    """Review request only; it never authorizes execution or production traffic."""

    schema_version: Literal["1.0.0"] = "1.0.0"
    proposal_id: str = Field(pattern=rf"^rtp_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    monitoring_report_id: str = Field(pattern=rf"^mon_{ID}$")
    monitoring_report_sha256: str = Field(pattern=SHA256)
    plan_id: str = Field(pattern=rf"^pln_{ID}$")
    plan_sha256: str = Field(pattern=SHA256)
    deployment_id: str = Field(pattern=rf"^dep_{ID}$")
    model_version_id: str = Field(pattern=rf"^mdl_{ID}$")
    trigger_alert_ids: list[str] = Field(min_length=1, max_length=7)
    trigger_alert_sha256s: list[str] = Field(min_length=1, max_length=7)
    proposal_status: Literal["pending_review"] = "pending_review"
    approval_request_sha256: str = Field(pattern=SHA256)
    approval_request: ApprovalRequest
    training_authorized: Literal[False] = False
    promotion_authorized: Literal[False] = False
    traffic_authorized: Literal[False] = False
    automatic_execution: Literal[False] = False
    created_at: datetime
    created_by: str = Field(pattern=rf"^svc_{ID}$")
    requested_by: str = Field(pattern=rf"^(usr|svc)_{ID}$")
    correlation_id: str = Field(min_length=1, max_length=120)

    @model_validator(mode="after")
    def validate_proposal(self) -> Self:
        if self.created_at.tzinfo is None:
            raise ValueError("retraining proposal timestamp must be timezone-aware")
        if len(self.trigger_alert_ids) != len(self.trigger_alert_sha256s):
            raise ValueError("retraining proposal alert evidence is inconsistent")
        if len(set(self.trigger_alert_ids)) != len(self.trigger_alert_ids):
            raise ValueError("retraining proposal alert IDs must be unique")
        if any(
            not item.startswith("alt_") or len(item) != 40
            for item in self.trigger_alert_ids
        ):
            raise ValueError("retraining proposal alert ID is invalid")
        approval = self.approval_request
        if (
            approval.kind != ApprovalKind.RETRAINING_PROPOSAL
            or approval.subject.resource_type != ResourceType.RETRAINING_PROPOSAL
            or approval.subject.resource_id != self.proposal_id
            or approval.subject.evidence_sha256 is not None
            or approval.organization_id != self.organization_id
            or approval.project_id != self.project_id
            or approval.requested_by != self.requested_by
            or approval.requested_at != self.created_at
            or approval.correlation_id != self.correlation_id
            or len(approval.policy.requirements) != 1
            or approval.policy.requirements[0].role != ActorRole.ML_REVIEWER
            or approval.policy.requirements[0].count != 1
            or approval.policy.required_distinct_approvers != 1
            or approval.policy.allow_requester_decision
        ):
            raise ValueError("retraining proposal approval boundary is invalid")
        expected_evidence = [
            (
                ResourceType.MONITORING_WINDOW,
                self.monitoring_report_id,
                self.monitoring_report_sha256,
            ),
            (ResourceType.PIPELINE_PLAN, self.plan_id, self.plan_sha256),
        ]
        actual_evidence = [
            (item.resource_type, item.resource_id, item.evidence_sha256)
            for item in approval.evidence
        ]
        if actual_evidence != expected_evidence:
            raise ValueError("retraining proposal approval evidence is invalid")
        if self.approval_request_sha256 != contract_fingerprint(approval):
            raise ValueError("approval_request_sha256 must fingerprint the exact request")
        return self


class MonitoringAlertEvaluationManifest(StrictModel):
    """Immutable threshold evaluation for one retained monitoring report."""

    schema_version: Literal["1.0.0"] = "1.0.0"
    evaluation_id: str = Field(pattern=rf"^ale_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    monitoring_report_id: str = Field(pattern=rf"^mon_{ID}$")
    monitoring_report_sha256: str = Field(pattern=SHA256)
    plan_id: str = Field(pattern=rf"^pln_{ID}$")
    plan_sha256: str = Field(pattern=SHA256)
    deployment_id: str = Field(pattern=rf"^dep_{ID}$")
    model_version_id: str = Field(pattern=rf"^mdl_{ID}$")
    policy_version: Literal["monitoring-alert-v1"] = "monitoring-alert-v1"
    evaluated_thresholds: dict[str, float]
    alerts: list[MonitoringAlert] = Field(default_factory=list, max_length=7)
    retraining_proposal_sha256: str | None = Field(default=None, pattern=SHA256)
    retraining_proposal: RetrainingProposal | None = None
    evaluated_at: datetime
    created_by: str = Field(pattern=rf"^svc_{ID}$")
    requested_by: str = Field(pattern=rf"^(usr|svc)_{ID}$")
    correlation_id: str = Field(min_length=1, max_length=120)
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9._:-]{16,200}$")
    raw_rows_logged: Literal[False] = False
    training_authorized: Literal[False] = False
    promotion_authorized: Literal[False] = False
    traffic_authorized: Literal[False] = False

    @model_validator(mode="after")
    def validate_manifest(self) -> Self:
        if self.evaluated_at.tzinfo is None:
            raise ValueError("monitoring alert evaluation timestamp must be timezone-aware")
        if set(self.evaluated_thresholds) != ALERT_THRESHOLD_NAMES:
            raise ValueError("monitoring alert evaluation thresholds are incomplete")
        if any(value <= 0 or value > 10 for value in self.evaluated_thresholds.values()):
            raise ValueError("monitoring alert evaluation threshold is invalid")
        expected_order = [
            metric
            for metric in ALERT_METRIC_ORDER
            if metric in {item.metric for item in self.alerts}
        ]
        if [item.metric for item in self.alerts] != expected_order:
            raise ValueError("monitoring alerts must be unique and canonically ordered")
        if any(item.monitoring_report_id != self.monitoring_report_id for item in self.alerts):
            raise ValueError("monitoring alerts do not match the evaluated report")
        proposal = self.retraining_proposal
        if bool(self.alerts) != (proposal is not None):
            raise ValueError("threshold breaches require one retraining proposal")
        if proposal is None:
            if self.retraining_proposal_sha256 is not None:
                raise ValueError("proposal fingerprint requires a proposal")
            return self
        if (
            proposal.organization_id != self.organization_id
            or proposal.project_id != self.project_id
            or proposal.monitoring_report_id != self.monitoring_report_id
            or proposal.monitoring_report_sha256 != self.monitoring_report_sha256
            or proposal.plan_id != self.plan_id
            or proposal.plan_sha256 != self.plan_sha256
            or proposal.deployment_id != self.deployment_id
            or proposal.model_version_id != self.model_version_id
            or proposal.created_at != self.evaluated_at
            or proposal.created_by != self.created_by
            or proposal.requested_by != self.requested_by
            or proposal.correlation_id != self.correlation_id
            or proposal.trigger_alert_ids != [item.alert_id for item in self.alerts]
            or proposal.trigger_alert_sha256s
            != [contract_fingerprint(item) for item in self.alerts]
            or self.retraining_proposal_sha256 != contract_fingerprint(proposal)
        ):
            raise ValueError("retraining proposal does not match the alert evaluation")
        return self
