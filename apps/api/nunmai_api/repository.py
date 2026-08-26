"""Repository boundary and the zero-setup in-memory adapter."""

from collections import defaultdict
from datetime import datetime
from functools import lru_cache
import os
from threading import RLock
from typing import Protocol

from nunmai_api.models import AuditEvent, Project
from nunmai_contracts.baseline import BaselineExperimentManifest
from nunmai_contracts.artifact_retention import (
    ArtifactOrphanCandidate,
    ArtifactOrphanResolution,
)
from nunmai_contracts.batch_prediction import BatchPredictionManifest
from nunmai_contracts.batch_execution import (
    BatchAttemptTransition,
    BatchExecutionState,
    BatchPredictionSubmission,
    build_batch_prediction_job,
)
from nunmai_contracts.candidate import CandidateExperimentManifest
from nunmai_contracts.candidate_acceptance import CandidateAcceptanceTransition
from nunmai_contracts.governance import (
    ApprovalDecision,
    ModelVersionState,
    contract_fingerprint,
)
from nunmai_contracts.model_package import ModelPackageManifest
from nunmai_contracts.monitoring import (
    DelayedLabelBatchManifest,
    MonitoringReportManifest,
)
from nunmai_contracts.monitoring_alert import MonitoringAlertEvaluationManifest
from nunmai_contracts.retraining_execution import (
    RetrainingCandidateComparisonManifest,
)
from nunmai_contracts.retraining_acceptance import (
    RetrainedCandidateAcceptanceTransition,
    RetrainedChallengerCandidate,
)
from nunmai_contracts.retrained_model_package import RetrainedModelPackageManifest
from nunmai_contracts.profile import SnapshotProfileResult
from nunmai_contracts.prediction_design import PredictionDesignProposal
from nunmai_contracts.prepared_dataset import PreparedDatasetManifest


class DuplicateProjectNameError(ValueError):
    pass


class OrganizationNotFoundError(ValueError):
    pass


class SnapshotConflictError(ValueError):
    pass


class PredictionDesignConflictError(ValueError):
    pass


class ApprovalDecisionConflictError(ValueError):
    pass


class PreparedDatasetConflictError(ValueError):
    pass


class BaselineExperimentConflictError(ValueError):
    pass


class CandidateExperimentConflictError(ValueError):
    pass


class CandidateAcceptanceConflictError(ValueError):
    pass


class ModelPackageConflictError(ValueError):
    pass


class BatchPredictionConflictError(ValueError):
    pass


class BatchExecutionConflictError(ValueError):
    pass


class DelayedLabelConflictError(ValueError):
    pass


class ArtifactOrphanConflictError(ValueError):
    pass


class MonitoringReportConflictError(ValueError):
    pass


class MonitoringAlertConflictError(ValueError):
    pass


class RetrainingComparisonConflictError(ValueError):
    pass


class RetrainedCandidateConflictError(ValueError):
    pass


class RetrainedModelPackageConflictError(ValueError):
    pass


class Repository(Protocol):
    def create_project(self, project: Project, event: AuditEvent) -> Project: ...

    def list_projects(self, organization_id: str) -> list[Project]: ...

    def get_project(self, organization_id: str, project_id: str) -> Project | None: ...

    def publish_snapshot_profile(
        self,
        result: SnapshotProfileResult,
        event: AuditEvent,
        idempotency_key: str,
    ) -> SnapshotProfileResult: ...

    def list_snapshot_profiles(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[SnapshotProfileResult]: ...

    def get_snapshot_profile(
        self,
        organization_id: str,
        project_id: str,
        dataset_version_id: str,
    ) -> SnapshotProfileResult | None: ...

    def publish_prediction_design(
        self,
        proposal: PredictionDesignProposal,
        events: list[AuditEvent],
        idempotency_key: str,
    ) -> PredictionDesignProposal: ...

    def list_prediction_designs(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[PredictionDesignProposal]: ...

    def get_prediction_design(
        self,
        organization_id: str,
        project_id: str,
        plan_id: str,
    ) -> PredictionDesignProposal | None: ...

    def list_approval_decisions(
        self,
        organization_id: str,
        approval_id: str,
    ) -> list[ApprovalDecision]: ...

    def get_approval_decision_by_actor(
        self,
        organization_id: str,
        approval_id: str,
        actor_id: str,
    ) -> ApprovalDecision | None: ...

    def append_approval_decision(
        self,
        decision: ApprovalDecision,
        event: AuditEvent,
    ) -> ApprovalDecision: ...

    def get_prepared_dataset_by_key(
        self,
        organization_id: str,
        project_id: str,
        idempotency_key: str,
    ) -> PreparedDatasetManifest | None: ...

    def list_prepared_datasets(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[PreparedDatasetManifest]: ...

    def publish_prepared_dataset(
        self,
        manifest: PreparedDatasetManifest,
        event: AuditEvent,
        idempotency_key: str,
    ) -> PreparedDatasetManifest: ...

    def get_prepared_dataset(
        self,
        organization_id: str,
        project_id: str,
        preparation_run_id: str,
    ) -> PreparedDatasetManifest | None: ...

    def get_baseline_by_preparation(
        self,
        organization_id: str,
        project_id: str,
        preparation_run_id: str,
    ) -> BaselineExperimentManifest | None: ...

    def list_baseline_experiments(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[BaselineExperimentManifest]: ...

    def publish_baseline_experiment(
        self,
        manifest: BaselineExperimentManifest,
        event: AuditEvent,
        idempotency_key: str,
    ) -> BaselineExperimentManifest: ...

    def get_candidate_by_baseline(
        self,
        organization_id: str,
        project_id: str,
        baseline_experiment_id: str,
    ) -> CandidateExperimentManifest | None: ...

    def get_candidate_experiment(
        self,
        organization_id: str,
        project_id: str,
        experiment_id: str,
    ) -> CandidateExperimentManifest | None: ...

    def list_candidate_experiments(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[CandidateExperimentManifest]: ...

    def publish_candidate_experiment(
        self,
        manifest: CandidateExperimentManifest,
        events: list[AuditEvent],
        idempotency_key: str,
    ) -> CandidateExperimentManifest: ...

    def get_model_version_state(
        self,
        organization_id: str,
        project_id: str,
        model_version_id: str,
    ) -> ModelVersionState | None: ...

    def get_candidate_acceptance_transition(
        self,
        organization_id: str,
        project_id: str,
        model_version_id: str,
    ) -> CandidateAcceptanceTransition | None: ...

    def append_candidate_acceptance_decision(
        self,
        decision: ApprovalDecision,
        decision_event: AuditEvent,
        transition: CandidateAcceptanceTransition | None,
        transition_event: AuditEvent | None,
    ) -> ApprovalDecision: ...

    def get_model_package_by_model(
        self,
        organization_id: str,
        project_id: str,
        model_version_id: str,
    ) -> ModelPackageManifest | None: ...

    def get_model_package(
        self,
        organization_id: str,
        project_id: str,
        deployment_id: str,
    ) -> ModelPackageManifest | None: ...

    def list_model_packages(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[ModelPackageManifest]: ...

    def publish_model_package(
        self,
        manifest: ModelPackageManifest,
        event: AuditEvent,
        idempotency_key: str,
    ) -> ModelPackageManifest: ...

    def get_batch_prediction_by_key(
        self,
        organization_id: str,
        project_id: str,
        idempotency_key: str,
    ) -> BatchPredictionManifest | None: ...

    def get_batch_prediction(
        self,
        organization_id: str,
        project_id: str,
        batch_job_id: str,
    ) -> BatchPredictionManifest | None: ...

    def list_batch_predictions(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[BatchPredictionManifest]: ...

    def publish_batch_prediction(
        self,
        manifest: BatchPredictionManifest,
        event: AuditEvent,
    ) -> BatchPredictionManifest: ...

    def get_batch_submission_by_key(
        self,
        organization_id: str,
        project_id: str,
        idempotency_key: str,
    ) -> BatchPredictionSubmission | None: ...

    def get_batch_submission(
        self,
        organization_id: str,
        project_id: str,
        batch_job_id: str,
    ) -> BatchPredictionSubmission | None: ...

    def list_batch_submissions(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[BatchPredictionSubmission]: ...

    def list_batch_attempt_transitions(
        self,
        organization_id: str,
        project_id: str,
        batch_job_id: str,
    ) -> list[BatchAttemptTransition]: ...

    def publish_batch_submission(
        self,
        submission: BatchPredictionSubmission,
        transition: BatchAttemptTransition,
        event: AuditEvent,
    ) -> BatchPredictionSubmission: ...

    def append_batch_attempt_transition(
        self,
        transition: BatchAttemptTransition,
        event: AuditEvent,
        manifest: BatchPredictionManifest | None = None,
    ) -> BatchAttemptTransition: ...

    def get_delayed_label_batch_by_key(
        self, organization_id: str, project_id: str, idempotency_key: str
    ) -> DelayedLabelBatchManifest | None: ...

    def get_delayed_label_batch(
        self, organization_id: str, project_id: str, label_batch_id: str
    ) -> DelayedLabelBatchManifest | None: ...

    def get_delayed_label_batch_for_prediction(
        self, organization_id: str, project_id: str, batch_job_id: str
    ) -> DelayedLabelBatchManifest | None: ...

    def list_delayed_label_batches_for_prediction(
        self, organization_id: str, project_id: str, batch_job_id: str
    ) -> list[DelayedLabelBatchManifest]: ...

    def list_delayed_label_batches(
        self, organization_id: str, project_id: str
    ) -> list[DelayedLabelBatchManifest]: ...

    def publish_delayed_label_batch(
        self,
        manifest: DelayedLabelBatchManifest,
        event: AuditEvent,
        prediction_membership_sha256s: tuple[str, ...],
    ) -> DelayedLabelBatchManifest: ...

    def register_artifact_orphans(
        self,
        candidates: tuple[ArtifactOrphanCandidate, ...],
        events: tuple[AuditEvent, ...],
    ) -> tuple[ArtifactOrphanCandidate, ...]: ...

    def list_eligible_artifact_orphans(
        self,
        organization_id: str,
        project_id: str,
        *,
        delete_before: datetime,
        limit: int,
    ) -> list[ArtifactOrphanCandidate]: ...

    def artifact_reference_exists(
        self, candidate: ArtifactOrphanCandidate
    ) -> bool: ...

    def resolve_artifact_orphan(
        self,
        resolution: ArtifactOrphanResolution,
        event: AuditEvent,
    ) -> ArtifactOrphanResolution: ...

    def get_monitoring_report_by_key(
        self, organization_id: str, project_id: str, idempotency_key: str
    ) -> MonitoringReportManifest | None: ...

    def get_monitoring_report(
        self, organization_id: str, project_id: str, monitoring_report_id: str
    ) -> MonitoringReportManifest | None: ...

    def list_monitoring_reports(
        self, organization_id: str, project_id: str
    ) -> list[MonitoringReportManifest]: ...

    def publish_monitoring_report(
        self, manifest: MonitoringReportManifest, event: AuditEvent
    ) -> MonitoringReportManifest: ...

    def get_monitoring_alert_evaluation_by_key(
        self, organization_id: str, project_id: str, idempotency_key: str
    ) -> MonitoringAlertEvaluationManifest | None: ...

    def get_monitoring_alert_evaluation(
        self, organization_id: str, project_id: str, evaluation_id: str
    ) -> MonitoringAlertEvaluationManifest | None: ...

    def get_monitoring_alert_evaluation_by_proposal(
        self, organization_id: str, project_id: str, proposal_id: str
    ) -> MonitoringAlertEvaluationManifest | None: ...

    def list_monitoring_alert_evaluations(
        self, organization_id: str, project_id: str
    ) -> list[MonitoringAlertEvaluationManifest]: ...

    def publish_monitoring_alert_evaluation(
        self, manifest: MonitoringAlertEvaluationManifest, events: list[AuditEvent]
    ) -> MonitoringAlertEvaluationManifest: ...

    def get_retraining_comparison_by_key(
        self, organization_id: str, project_id: str, idempotency_key: str
    ) -> RetrainingCandidateComparisonManifest | None: ...

    def get_retraining_comparison(
        self, organization_id: str, project_id: str, comparison_id: str
    ) -> RetrainingCandidateComparisonManifest | None: ...

    def get_retraining_comparison_by_proposal(
        self, organization_id: str, project_id: str, proposal_id: str
    ) -> RetrainingCandidateComparisonManifest | None: ...

    def list_retraining_comparisons(
        self, organization_id: str, project_id: str
    ) -> list[RetrainingCandidateComparisonManifest]: ...

    def publish_retraining_comparison(
        self,
        manifest: RetrainingCandidateComparisonManifest,
        events: list[AuditEvent],
    ) -> RetrainingCandidateComparisonManifest: ...

    def get_retrained_candidate_by_key(
        self, organization_id: str, project_id: str, idempotency_key: str
    ) -> RetrainedChallengerCandidate | None: ...

    def get_retrained_candidate_by_comparison(
        self, organization_id: str, project_id: str, comparison_id: str
    ) -> RetrainedChallengerCandidate | None: ...

    def get_retrained_candidate_acceptance_transition(
        self, organization_id: str, project_id: str, model_version_id: str
    ) -> RetrainedCandidateAcceptanceTransition | None: ...

    def publish_retrained_candidate(
        self, candidate: RetrainedChallengerCandidate, events: list[AuditEvent]
    ) -> RetrainedChallengerCandidate: ...

    def append_retrained_candidate_acceptance_decision(
        self,
        decision: ApprovalDecision,
        decision_event: AuditEvent,
        transition: RetrainedCandidateAcceptanceTransition | None,
        transition_event: AuditEvent | None,
    ) -> ApprovalDecision: ...

    def get_retrained_model_package_by_model(
        self, organization_id: str, project_id: str, model_version_id: str
    ) -> RetrainedModelPackageManifest | None: ...

    def get_retrained_model_package(
        self, organization_id: str, project_id: str, deployment_id: str
    ) -> RetrainedModelPackageManifest | None: ...

    def list_retrained_model_packages(
        self, organization_id: str, project_id: str
    ) -> list[RetrainedModelPackageManifest]: ...

    def publish_retrained_model_package(
        self,
        manifest: RetrainedModelPackageManifest,
        event: AuditEvent,
        idempotency_key: str,
    ) -> RetrainedModelPackageManifest: ...

    def append_audit_event(self, event: AuditEvent) -> AuditEvent: ...

    def list_audit_events(self, organization_id: str) -> list[AuditEvent]: ...


class InMemoryRepository(Repository):
    def __init__(self) -> None:
        self._projects: dict[str, dict[str, Project]] = defaultdict(dict)
        self._audit_events: dict[str, list[AuditEvent]] = defaultdict(list)
        self._snapshot_profiles: dict[
            str, dict[str, dict[str, SnapshotProfileResult]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._prediction_designs: dict[
            str, dict[str, dict[str, PredictionDesignProposal]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._prediction_design_keys: dict[
            str, dict[str, dict[str, str]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._approval_decisions: dict[
            str, dict[str, dict[str, ApprovalDecision]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._prepared_datasets: dict[
            str, dict[str, dict[str, PreparedDatasetManifest]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._prepared_dataset_keys: dict[
            str, dict[str, dict[str, str]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._baseline_experiments: dict[
            str, dict[str, dict[str, BaselineExperimentManifest]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._baseline_by_preparation: dict[
            str, dict[str, dict[str, str]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._baseline_keys: dict[
            str, dict[str, dict[str, str]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._candidate_experiments: dict[
            str, dict[str, dict[str, CandidateExperimentManifest]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._candidate_by_baseline: dict[
            str, dict[str, dict[str, str]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._candidate_keys: dict[
            str, dict[str, dict[str, str]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._model_states: dict[
            str, dict[str, dict[str, ModelVersionState]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._candidate_acceptance_transitions: dict[
            str, dict[str, dict[str, CandidateAcceptanceTransition]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._model_packages: dict[
            str, dict[str, dict[str, ModelPackageManifest]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._model_package_by_model: dict[
            str, dict[str, dict[str, str]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._model_package_keys: dict[
            str, dict[str, dict[str, str]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._batch_predictions: dict[
            str, dict[str, dict[str, BatchPredictionManifest]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._batch_prediction_keys: dict[
            str, dict[str, dict[str, str]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._batch_submissions: dict[
            str, dict[str, dict[str, BatchPredictionSubmission]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._batch_submission_keys: dict[
            str, dict[str, dict[str, str]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._batch_attempt_transitions: dict[
            str, dict[str, dict[str, list[BatchAttemptTransition]]]
        ] = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
        self._delayed_label_batches: dict[
            str, dict[str, dict[str, DelayedLabelBatchManifest]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._delayed_label_keys: dict[
            str, dict[str, dict[str, str]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._delayed_label_by_prediction: dict[
            str, dict[str, dict[str, list[str]]]
        ] = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
        self._delayed_label_memberships: dict[
            str, dict[str, dict[str, str]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._artifact_orphans: dict[
            str, dict[str, dict[str, ArtifactOrphanCandidate]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._artifact_orphan_by_uri: dict[
            str, dict[str, dict[str, str]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._artifact_orphan_resolutions: dict[
            str, dict[str, dict[str, ArtifactOrphanResolution]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._monitoring_reports: dict[
            str, dict[str, dict[str, MonitoringReportManifest]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._monitoring_report_keys: dict[
            str, dict[str, dict[str, str]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._monitoring_report_by_label: dict[
            str, dict[str, dict[str, str]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._monitoring_alert_evaluations: dict[
            str, dict[str, dict[str, MonitoringAlertEvaluationManifest]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._monitoring_alert_evaluation_keys: dict[
            str, dict[str, dict[str, str]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._monitoring_alert_evaluation_by_report: dict[
            str, dict[str, dict[str, str]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._monitoring_alert_evaluation_by_proposal: dict[
            str, dict[str, dict[str, str]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._retraining_comparisons: dict[
            str, dict[str, dict[str, RetrainingCandidateComparisonManifest]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._retraining_comparison_keys: dict[
            str, dict[str, dict[str, str]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._retraining_comparison_by_proposal: dict[
            str, dict[str, dict[str, str]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._retrained_candidates: dict[
            str, dict[str, dict[str, RetrainedChallengerCandidate]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._retrained_candidate_keys: dict[
            str, dict[str, dict[str, str]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._retrained_candidate_by_comparison: dict[
            str, dict[str, dict[str, str]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._retrained_acceptance_transitions: dict[
            str, dict[str, dict[str, RetrainedCandidateAcceptanceTransition]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._retrained_model_packages: dict[
            str, dict[str, dict[str, RetrainedModelPackageManifest]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._retrained_model_package_by_model: dict[
            str, dict[str, dict[str, str]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._retrained_model_package_keys: dict[
            str, dict[str, dict[str, str]]
        ] = defaultdict(lambda: defaultdict(dict))
        self._lock = RLock()

    def clear(self) -> None:
        with self._lock:
            self._projects.clear()
            self._audit_events.clear()
            self._snapshot_profiles.clear()
            self._prediction_designs.clear()
            self._prediction_design_keys.clear()
            self._approval_decisions.clear()
            self._prepared_datasets.clear()
            self._prepared_dataset_keys.clear()
            self._baseline_experiments.clear()
            self._baseline_by_preparation.clear()
            self._baseline_keys.clear()
            self._candidate_experiments.clear()
            self._candidate_by_baseline.clear()
            self._candidate_keys.clear()
            self._model_states.clear()
            self._candidate_acceptance_transitions.clear()
            self._model_packages.clear()
            self._model_package_by_model.clear()
            self._model_package_keys.clear()
            self._batch_predictions.clear()
            self._batch_prediction_keys.clear()
            self._batch_submissions.clear()
            self._batch_submission_keys.clear()
            self._batch_attempt_transitions.clear()
            self._delayed_label_batches.clear()
            self._delayed_label_keys.clear()
            self._delayed_label_by_prediction.clear()
            self._delayed_label_memberships.clear()
            self._artifact_orphans.clear()
            self._artifact_orphan_by_uri.clear()
            self._artifact_orphan_resolutions.clear()
            self._monitoring_reports.clear()
            self._monitoring_report_keys.clear()
            self._monitoring_report_by_label.clear()
            self._monitoring_alert_evaluations.clear()
            self._monitoring_alert_evaluation_keys.clear()
            self._monitoring_alert_evaluation_by_report.clear()
            self._monitoring_alert_evaluation_by_proposal.clear()
            self._retraining_comparisons.clear()
            self._retraining_comparison_keys.clear()
            self._retraining_comparison_by_proposal.clear()
            self._retrained_candidates.clear()
            self._retrained_candidate_keys.clear()
            self._retrained_candidate_by_comparison.clear()
            self._retrained_acceptance_transitions.clear()
            self._retrained_model_packages.clear()
            self._retrained_model_package_by_model.clear()
            self._retrained_model_package_keys.clear()

    def create_project(self, project: Project, event: AuditEvent) -> Project:
        with self._lock:
            tenant_projects = self._projects[project.organization_id]
            if any(
                item.name.casefold() == project.name.casefold()
                for item in tenant_projects.values()
            ):
                raise DuplicateProjectNameError(project.name)
            tenant_projects[project.id] = project
            self._audit_events[project.organization_id].append(event)
            return project

    def list_projects(self, organization_id: str) -> list[Project]:
        with self._lock:
            return list(self._projects[organization_id].values())

    def get_project(self, organization_id: str, project_id: str) -> Project | None:
        with self._lock:
            return self._projects[organization_id].get(project_id)

    def publish_snapshot_profile(
        self,
        result: SnapshotProfileResult,
        event: AuditEvent,
        idempotency_key: str,
    ) -> SnapshotProfileResult:
        del idempotency_key
        with self._lock:
            tenant_profiles = self._snapshot_profiles[result.profile.organization_id][
                result.profile.project_id
            ]
            existing = tenant_profiles.get(result.snapshot.dataset_version_id)
            if existing is not None:
                if existing != result:
                    raise SnapshotConflictError(result.snapshot.dataset_version_id)
                return existing
            tenant_profiles[result.snapshot.dataset_version_id] = result
            self._audit_events[result.profile.organization_id].append(event)
            return result

    def list_snapshot_profiles(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[SnapshotProfileResult]:
        with self._lock:
            return list(self._snapshot_profiles[organization_id][project_id].values())

    def get_snapshot_profile(
        self,
        organization_id: str,
        project_id: str,
        dataset_version_id: str,
    ) -> SnapshotProfileResult | None:
        with self._lock:
            return self._snapshot_profiles[organization_id][project_id].get(
                dataset_version_id
            )

    def publish_prediction_design(
        self,
        proposal: PredictionDesignProposal,
        events: list[AuditEvent],
        idempotency_key: str,
    ) -> PredictionDesignProposal:
        with self._lock:
            tenant_designs = self._prediction_designs[proposal.organization_id][
                proposal.project_id
            ]
            tenant_keys = self._prediction_design_keys[proposal.organization_id][
                proposal.project_id
            ]
            keyed_plan_id = tenant_keys.get(idempotency_key)
            if keyed_plan_id is not None and keyed_plan_id != proposal.plan.plan_id:
                raise PredictionDesignConflictError(idempotency_key)
            existing = tenant_designs.get(proposal.plan.plan_id)
            if existing is not None:
                if existing != proposal:
                    raise PredictionDesignConflictError(proposal.plan.plan_id)
                return existing
            tenant_designs[proposal.plan.plan_id] = proposal
            tenant_keys[idempotency_key] = proposal.plan.plan_id
            self._audit_events[proposal.organization_id].extend(events)
            return proposal

    def list_prediction_designs(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[PredictionDesignProposal]:
        with self._lock:
            return list(self._prediction_designs[organization_id][project_id].values())

    def get_prediction_design(
        self,
        organization_id: str,
        project_id: str,
        plan_id: str,
    ) -> PredictionDesignProposal | None:
        with self._lock:
            return self._prediction_designs[organization_id][project_id].get(plan_id)

    def list_approval_decisions(
        self,
        organization_id: str,
        approval_id: str,
    ) -> list[ApprovalDecision]:
        with self._lock:
            decisions = self._approval_decisions[organization_id][approval_id]
            return sorted(
                decisions.values(),
                key=lambda item: (item.decided_at, item.decision_id),
            )

    def get_approval_decision_by_actor(
        self,
        organization_id: str,
        approval_id: str,
        actor_id: str,
    ) -> ApprovalDecision | None:
        with self._lock:
            return self._approval_decisions[organization_id][approval_id].get(actor_id)

    def append_approval_decision(
        self,
        decision: ApprovalDecision,
        event: AuditEvent,
    ) -> ApprovalDecision:
        with self._lock:
            decisions = self._approval_decisions[decision.organization_id][
                decision.approval_id
            ]
            existing = decisions.get(decision.decided_by)
            if existing is not None:
                if existing != decision:
                    raise ApprovalDecisionConflictError(decision.decided_by)
                return existing
            decisions[decision.decided_by] = decision
            self._audit_events[decision.organization_id].append(event)
            return decision

    def get_prepared_dataset_by_key(
        self,
        organization_id: str,
        project_id: str,
        idempotency_key: str,
    ) -> PreparedDatasetManifest | None:
        with self._lock:
            run_id = self._prepared_dataset_keys[organization_id][project_id].get(
                idempotency_key
            )
            if run_id is None:
                return None
            return self._prepared_datasets[organization_id][project_id].get(run_id)

    def list_prepared_datasets(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[PreparedDatasetManifest]:
        with self._lock:
            return sorted(
                self._prepared_datasets[organization_id][project_id].values(),
                key=lambda item: (item.created_at, item.preparation_run_id),
                reverse=True,
            )

    def publish_prepared_dataset(
        self,
        manifest: PreparedDatasetManifest,
        event: AuditEvent,
        idempotency_key: str,
    ) -> PreparedDatasetManifest:
        with self._lock:
            datasets = self._prepared_datasets[manifest.organization_id][
                manifest.project_id
            ]
            keys = self._prepared_dataset_keys[manifest.organization_id][
                manifest.project_id
            ]
            keyed_run_id = keys.get(idempotency_key)
            if keyed_run_id is not None:
                existing = datasets[keyed_run_id]
                if existing != manifest:
                    raise PreparedDatasetConflictError(idempotency_key)
                return existing
            existing = datasets.get(manifest.preparation_run_id)
            if existing is not None:
                if existing != manifest:
                    raise PreparedDatasetConflictError(manifest.preparation_run_id)
                return existing
            datasets[manifest.preparation_run_id] = manifest
            keys[idempotency_key] = manifest.preparation_run_id
            self._audit_events[manifest.organization_id].append(event)
            return manifest

    def get_prepared_dataset(
        self,
        organization_id: str,
        project_id: str,
        preparation_run_id: str,
    ) -> PreparedDatasetManifest | None:
        with self._lock:
            return self._prepared_datasets[organization_id][project_id].get(
                preparation_run_id
            )

    def get_baseline_by_preparation(
        self,
        organization_id: str,
        project_id: str,
        preparation_run_id: str,
    ) -> BaselineExperimentManifest | None:
        with self._lock:
            experiment_id = self._baseline_by_preparation[organization_id][
                project_id
            ].get(preparation_run_id)
            if experiment_id is None:
                return None
            return self._baseline_experiments[organization_id][project_id].get(
                experiment_id
            )

    def list_baseline_experiments(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[BaselineExperimentManifest]:
        with self._lock:
            return sorted(
                self._baseline_experiments[organization_id][project_id].values(),
                key=lambda item: (item.created_at, item.experiment_id),
                reverse=True,
            )

    def publish_baseline_experiment(
        self,
        manifest: BaselineExperimentManifest,
        event: AuditEvent,
        idempotency_key: str,
    ) -> BaselineExperimentManifest:
        with self._lock:
            experiments = self._baseline_experiments[manifest.organization_id][
                manifest.project_id
            ]
            preparation_index = self._baseline_by_preparation[
                manifest.organization_id
            ][manifest.project_id]
            keys = self._baseline_keys[manifest.organization_id][manifest.project_id]
            existing_id = preparation_index.get(manifest.preparation_run_id)
            keyed_id = keys.get(idempotency_key)
            for candidate_id in (existing_id, keyed_id, manifest.experiment_id):
                if candidate_id is None:
                    continue
                existing = experiments.get(candidate_id)
                if existing is not None:
                    if existing != manifest:
                        raise BaselineExperimentConflictError(candidate_id)
                    return existing
            experiments[manifest.experiment_id] = manifest
            preparation_index[manifest.preparation_run_id] = manifest.experiment_id
            keys[idempotency_key] = manifest.experiment_id
            self._model_states[manifest.organization_id][manifest.project_id][
                manifest.model_version_id
            ] = manifest.model_state
            self._audit_events[manifest.organization_id].append(event)
            return manifest

    def get_candidate_by_baseline(
        self,
        organization_id: str,
        project_id: str,
        baseline_experiment_id: str,
    ) -> CandidateExperimentManifest | None:
        with self._lock:
            experiment_id = self._candidate_by_baseline[organization_id][
                project_id
            ].get(baseline_experiment_id)
            if experiment_id is None:
                return None
            return self._candidate_experiments[organization_id][project_id].get(
                experiment_id
            )

    def list_candidate_experiments(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[CandidateExperimentManifest]:
        with self._lock:
            return sorted(
                self._candidate_experiments[organization_id][project_id].values(),
                key=lambda item: (item.created_at, item.experiment_id),
                reverse=True,
            )

    def get_candidate_experiment(
        self,
        organization_id: str,
        project_id: str,
        experiment_id: str,
    ) -> CandidateExperimentManifest | None:
        with self._lock:
            return self._candidate_experiments[organization_id][project_id].get(
                experiment_id
            )

    def publish_candidate_experiment(
        self,
        manifest: CandidateExperimentManifest,
        events: list[AuditEvent],
        idempotency_key: str,
    ) -> CandidateExperimentManifest:
        with self._lock:
            experiments = self._candidate_experiments[manifest.organization_id][
                manifest.project_id
            ]
            baseline_index = self._candidate_by_baseline[manifest.organization_id][
                manifest.project_id
            ]
            keys = self._candidate_keys[manifest.organization_id][manifest.project_id]
            existing_id = baseline_index.get(manifest.baseline_experiment_id)
            keyed_id = keys.get(idempotency_key)
            for candidate_id in (existing_id, keyed_id, manifest.experiment_id):
                if candidate_id is None:
                    continue
                existing = experiments.get(candidate_id)
                if existing is not None:
                    if existing != manifest:
                        raise CandidateExperimentConflictError(candidate_id)
                    return existing
            experiments[manifest.experiment_id] = manifest
            baseline_index[manifest.baseline_experiment_id] = manifest.experiment_id
            keys[idempotency_key] = manifest.experiment_id
            self._model_states[manifest.organization_id][manifest.project_id][
                manifest.model_version_id
            ] = manifest.model_state
            self._audit_events[manifest.organization_id].extend(events)
            return manifest

    def get_model_version_state(
        self,
        organization_id: str,
        project_id: str,
        model_version_id: str,
    ) -> ModelVersionState | None:
        with self._lock:
            return self._model_states[organization_id][project_id].get(
                model_version_id
            )

    def get_candidate_acceptance_transition(
        self,
        organization_id: str,
        project_id: str,
        model_version_id: str,
    ) -> CandidateAcceptanceTransition | None:
        with self._lock:
            return self._candidate_acceptance_transitions[organization_id][
                project_id
            ].get(model_version_id)

    def append_candidate_acceptance_decision(
        self,
        decision: ApprovalDecision,
        decision_event: AuditEvent,
        transition: CandidateAcceptanceTransition | None,
        transition_event: AuditEvent | None,
    ) -> ApprovalDecision:
        with self._lock:
            decisions = self._approval_decisions[decision.organization_id][
                decision.approval_id
            ]
            existing = decisions.get(decision.decided_by)
            if existing is not None:
                if existing != decision:
                    raise CandidateAcceptanceConflictError(decision.decided_by)
                return existing
            states = self._model_states[decision.organization_id][decision.project_id]
            candidates = self._candidate_experiments[decision.organization_id][
                decision.project_id
            ].values()
            candidate = next(
                (
                    item
                    for item in candidates
                    if item.approval_request is not None
                    and item.approval_request.approval_id == decision.approval_id
                ),
                None,
            )
            if (
                candidate is None
                or states.get(candidate.model_version_id)
                != ModelVersionState.CANDIDATE
            ):
                raise CandidateAcceptanceConflictError(decision.approval_id)
            if transition is not None:
                if transition_event is None:
                    raise ValueError("a terminal transition requires an audit event")
                existing_transition = self._candidate_acceptance_transitions[
                    decision.organization_id
                ][decision.project_id].get(transition.model_version_id)
                if (
                    transition.model_version_id != candidate.model_version_id
                    or existing_transition is not None
                ):
                    raise CandidateAcceptanceConflictError(transition.model_version_id)
            elif transition_event is not None:
                raise ValueError("a transition audit event requires transition evidence")

            decisions[decision.decided_by] = decision
            self._audit_events[decision.organization_id].append(decision_event)
            if transition is not None:
                states[transition.model_version_id] = transition.to_state
                self._candidate_acceptance_transitions[decision.organization_id][
                    decision.project_id
                ][transition.model_version_id] = transition
                assert transition_event is not None
                self._audit_events[decision.organization_id].append(transition_event)
            return decision

    def get_model_package_by_model(
        self,
        organization_id: str,
        project_id: str,
        model_version_id: str,
    ) -> ModelPackageManifest | None:
        with self._lock:
            deployment_id = self._model_package_by_model[organization_id][
                project_id
            ].get(model_version_id)
            if deployment_id is None:
                return None
            return self._model_packages[organization_id][project_id].get(deployment_id)

    def get_model_package(
        self,
        organization_id: str,
        project_id: str,
        deployment_id: str,
    ) -> ModelPackageManifest | None:
        with self._lock:
            return self._model_packages[organization_id][project_id].get(deployment_id)

    def list_model_packages(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[ModelPackageManifest]:
        with self._lock:
            return sorted(
                self._model_packages[organization_id][project_id].values(),
                key=lambda item: (item.created_at, item.deployment_id),
                reverse=True,
            )

    def publish_model_package(
        self,
        manifest: ModelPackageManifest,
        event: AuditEvent,
        idempotency_key: str,
    ) -> ModelPackageManifest:
        with self._lock:
            if (
                self._model_states[manifest.organization_id][manifest.project_id].get(
                    manifest.model_version_id
                )
                != ModelVersionState.ACCEPTED
            ):
                raise ModelPackageConflictError(manifest.model_version_id)
            transition = self._candidate_acceptance_transitions[
                manifest.organization_id
            ][manifest.project_id].get(manifest.model_version_id)
            if transition != manifest.acceptance_transition:
                raise ModelPackageConflictError(manifest.acceptance_transition.transition_id)
            packages = self._model_packages[manifest.organization_id][
                manifest.project_id
            ]
            model_index = self._model_package_by_model[manifest.organization_id][
                manifest.project_id
            ]
            keys = self._model_package_keys[manifest.organization_id][
                manifest.project_id
            ]
            existing_id = model_index.get(manifest.model_version_id)
            keyed_id = keys.get(idempotency_key)
            for deployment_id in (existing_id, keyed_id, manifest.deployment_id):
                if deployment_id is None:
                    continue
                existing = packages.get(deployment_id)
                if existing is not None:
                    if existing != manifest:
                        raise ModelPackageConflictError(deployment_id)
                    return existing
            packages[manifest.deployment_id] = manifest
            model_index[manifest.model_version_id] = manifest.deployment_id
            keys[idempotency_key] = manifest.deployment_id
            self._audit_events[manifest.organization_id].append(event)
            return manifest

    def get_batch_prediction_by_key(
        self,
        organization_id: str,
        project_id: str,
        idempotency_key: str,
    ) -> BatchPredictionManifest | None:
        with self._lock:
            batch_job_id = self._batch_prediction_keys[organization_id][
                project_id
            ].get(idempotency_key)
            if batch_job_id is None:
                return None
            return self._batch_predictions[organization_id][project_id].get(
                batch_job_id
            )

    def get_batch_prediction(
        self,
        organization_id: str,
        project_id: str,
        batch_job_id: str,
    ) -> BatchPredictionManifest | None:
        with self._lock:
            return self._batch_predictions[organization_id][project_id].get(
                batch_job_id
            )

    def list_batch_predictions(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[BatchPredictionManifest]:
        with self._lock:
            return sorted(
                self._batch_predictions[organization_id][project_id].values(),
                key=lambda item: (item.completed_at, item.batch_job_id),
                reverse=True,
            )

    def publish_batch_prediction(
        self,
        manifest: BatchPredictionManifest,
        event: AuditEvent,
    ) -> BatchPredictionManifest:
        with self._lock:
            package = self._model_packages[manifest.organization_id][
                manifest.project_id
            ].get(manifest.deployment_id)
            if (
                package is None
                or contract_fingerprint(package) != manifest.package_manifest_sha256
                or package.model_version_id != manifest.model_version_id
            ):
                raise BatchPredictionConflictError(manifest.deployment_id)
            jobs = self._batch_predictions[manifest.organization_id][
                manifest.project_id
            ]
            keys = self._batch_prediction_keys[manifest.organization_id][
                manifest.project_id
            ]
            keyed_id = keys.get(manifest.idempotency_key)
            for job_id in (keyed_id, manifest.batch_job_id):
                if job_id is None:
                    continue
                existing = jobs.get(job_id)
                if existing is not None:
                    if existing != manifest:
                        raise BatchPredictionConflictError(job_id)
                    return existing
            jobs[manifest.batch_job_id] = manifest
            keys[manifest.idempotency_key] = manifest.batch_job_id
            self._audit_events[manifest.organization_id].append(event)
            return manifest

    def get_batch_submission_by_key(
        self,
        organization_id: str,
        project_id: str,
        idempotency_key: str,
    ) -> BatchPredictionSubmission | None:
        with self._lock:
            batch_job_id = self._batch_submission_keys[organization_id][
                project_id
            ].get(idempotency_key)
            if batch_job_id is None:
                return None
            return self._batch_submissions[organization_id][project_id].get(
                batch_job_id
            )

    def get_batch_submission(
        self,
        organization_id: str,
        project_id: str,
        batch_job_id: str,
    ) -> BatchPredictionSubmission | None:
        with self._lock:
            return self._batch_submissions[organization_id][project_id].get(
                batch_job_id
            )

    def list_batch_submissions(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[BatchPredictionSubmission]:
        with self._lock:
            return sorted(
                self._batch_submissions[organization_id][project_id].values(),
                key=lambda item: (item.submitted_at, item.batch_job_id),
                reverse=True,
            )

    def list_batch_attempt_transitions(
        self,
        organization_id: str,
        project_id: str,
        batch_job_id: str,
    ) -> list[BatchAttemptTransition]:
        with self._lock:
            return list(
                self._batch_attempt_transitions[organization_id][project_id][
                    batch_job_id
                ]
            )

    def publish_batch_submission(
        self,
        submission: BatchPredictionSubmission,
        transition: BatchAttemptTransition,
        event: AuditEvent,
    ) -> BatchPredictionSubmission:
        with self._lock:
            package = self._model_packages[submission.organization_id][
                submission.project_id
            ].get(submission.deployment_id)
            if (
                package is None
                or package.model_version_id != submission.model_version_id
                or contract_fingerprint(package) != submission.package_manifest_sha256
                or transition.organization_id != submission.organization_id
                or transition.project_id != submission.project_id
                or transition.batch_job_id != submission.batch_job_id
                or transition.attempt_number != 1
                or transition.sequence != 1
                or transition.state != BatchExecutionState.SUBMITTED
            ):
                raise BatchExecutionConflictError(submission.batch_job_id)
            submissions = self._batch_submissions[submission.organization_id][
                submission.project_id
            ]
            keys = self._batch_submission_keys[submission.organization_id][
                submission.project_id
            ]
            existing_id = keys.get(submission.idempotency_key)
            for batch_job_id in (existing_id, submission.batch_job_id):
                if batch_job_id is None:
                    continue
                existing = submissions.get(batch_job_id)
                if existing is not None:
                    if existing != submission:
                        raise BatchExecutionConflictError(batch_job_id)
                    return existing
            submissions[submission.batch_job_id] = submission
            keys[submission.idempotency_key] = submission.batch_job_id
            self._batch_attempt_transitions[submission.organization_id][
                submission.project_id
            ][submission.batch_job_id].append(transition)
            self._audit_events[submission.organization_id].append(event)
            return submission

    def append_batch_attempt_transition(
        self,
        transition: BatchAttemptTransition,
        event: AuditEvent,
        manifest: BatchPredictionManifest | None = None,
    ) -> BatchAttemptTransition:
        with self._lock:
            organization_id = transition.organization_id
            project_id = transition.project_id
            if event.organization_id != organization_id:
                raise BatchExecutionConflictError(transition.transition_id)
            submission = self._batch_submissions[organization_id][project_id].get(
                transition.batch_job_id
            )
            if submission is None:
                raise BatchExecutionConflictError(transition.batch_job_id)
            transitions = self._batch_attempt_transitions[organization_id][project_id][
                transition.batch_job_id
            ]
            existing = next(
                (
                    item
                    for item in transitions
                    if item.transition_id == transition.transition_id
                ),
                None,
            )
            if existing is not None:
                if existing != transition:
                    raise BatchExecutionConflictError(transition.transition_id)
                return existing
            result = self._batch_predictions[organization_id][project_id].get(
                transition.batch_job_id
            )
            candidate_result = manifest if manifest is not None else result
            try:
                build_batch_prediction_job(
                    submission,
                    [*transitions, transition],
                    candidate_result,
                )
            except ValueError as exc:
                raise BatchExecutionConflictError(transition.transition_id) from exc
            if transition.state == BatchExecutionState.SUCCEEDED:
                if manifest is None:
                    raise BatchExecutionConflictError("batch result is required")
                package = self._model_packages[organization_id][project_id].get(
                    manifest.deployment_id
                )
                if (
                    package is None
                    or contract_fingerprint(package)
                    != manifest.package_manifest_sha256
                    or manifest.input_artifact != submission.input_artifact
                ):
                    raise BatchExecutionConflictError(manifest.batch_job_id)
                self._batch_predictions[organization_id][project_id][
                    manifest.batch_job_id
                ] = manifest
                self._batch_prediction_keys[organization_id][project_id][
                    manifest.idempotency_key
                ] = manifest.batch_job_id
            elif manifest is not None:
                raise BatchExecutionConflictError("terminal result is not allowed")
            transitions.append(transition)
            self._audit_events[organization_id].append(event)
            return transition

    def get_delayed_label_batch_by_key(
        self,
        organization_id: str,
        project_id: str,
        idempotency_key: str,
    ) -> DelayedLabelBatchManifest | None:
        with self._lock:
            label_batch_id = self._delayed_label_keys[organization_id][
                project_id
            ].get(idempotency_key)
            if label_batch_id is None:
                return None
            return self._delayed_label_batches[organization_id][project_id].get(
                label_batch_id
            )

    def get_delayed_label_batch(
        self,
        organization_id: str,
        project_id: str,
        label_batch_id: str,
    ) -> DelayedLabelBatchManifest | None:
        with self._lock:
            return self._delayed_label_batches[organization_id][project_id].get(
                label_batch_id
            )

    def get_delayed_label_batch_for_prediction(
        self,
        organization_id: str,
        project_id: str,
        batch_job_id: str,
    ) -> DelayedLabelBatchManifest | None:
        with self._lock:
            label_batch_ids = self._delayed_label_by_prediction[organization_id][
                project_id
            ].get(batch_job_id, [])
            if not label_batch_ids:
                return None
            return self._delayed_label_batches[organization_id][project_id].get(
                label_batch_ids[-1]
            )

    def list_delayed_label_batches_for_prediction(
        self,
        organization_id: str,
        project_id: str,
        batch_job_id: str,
    ) -> list[DelayedLabelBatchManifest]:
        with self._lock:
            batches = self._delayed_label_batches[organization_id][project_id]
            return [
                batches[label_batch_id]
                for label_batch_id in self._delayed_label_by_prediction[
                    organization_id
                ][project_id].get(batch_job_id, [])
            ]

    def list_delayed_label_batches(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[DelayedLabelBatchManifest]:
        with self._lock:
            return sorted(
                self._delayed_label_batches[organization_id][project_id].values(),
                key=lambda item: (item.received_at, item.label_batch_id),
                reverse=True,
            )

    def publish_delayed_label_batch(
        self,
        manifest: DelayedLabelBatchManifest,
        event: AuditEvent,
        prediction_membership_sha256s: tuple[str, ...],
    ) -> DelayedLabelBatchManifest:
        with self._lock:
            prediction = self._batch_predictions[manifest.organization_id][
                manifest.project_id
            ].get(manifest.batch_job_id)
            if (
                prediction is None
                or contract_fingerprint(prediction)
                != manifest.prediction_manifest_sha256
                or prediction.output_artifact.sha256
                != manifest.prediction_output_sha256
                or event.organization_id != manifest.organization_id
            ):
                raise DelayedLabelConflictError(manifest.batch_job_id)
            batches = self._delayed_label_batches[manifest.organization_id][
                manifest.project_id
            ]
            keys = self._delayed_label_keys[manifest.organization_id][
                manifest.project_id
            ]
            by_prediction = self._delayed_label_by_prediction[
                manifest.organization_id
            ][manifest.project_id]
            existing_ids = {
                manifest.label_batch_id,
                keys.get(manifest.idempotency_key),
            }
            for label_batch_id in existing_ids:
                if label_batch_id is None:
                    continue
                existing = batches.get(label_batch_id)
                if existing is not None:
                    if existing != manifest:
                        raise DelayedLabelConflictError(label_batch_id)
                    return existing
            prediction_batches = by_prediction[manifest.batch_job_id]
            ordered = [batches[label_batch_id] for label_batch_id in prediction_batches]
            previous = ordered[-1] if ordered else None
            expected_cumulative_count = sum(item.row_count for item in ordered) + manifest.row_count
            if (
                len(prediction_membership_sha256s) != manifest.row_count
                or len(set(prediction_membership_sha256s)) != manifest.row_count
                or manifest.sequence_number != len(ordered) + 1
                or manifest.previous_label_batch_id
                != (previous.label_batch_id if previous is not None else None)
                or manifest.previous_label_manifest_sha256
                != (contract_fingerprint(previous) if previous is not None else None)
                or manifest.cumulative_coverage is None
                or manifest.cumulative_coverage.labeled_count
                != expected_cumulative_count
            ):
                raise DelayedLabelConflictError(manifest.label_batch_id)
            memberships = self._delayed_label_memberships[manifest.organization_id][
                manifest.project_id
            ]
            if any(item in memberships for item in prediction_membership_sha256s):
                raise DelayedLabelConflictError(manifest.label_batch_id)
            batches[manifest.label_batch_id] = manifest
            keys[manifest.idempotency_key] = manifest.label_batch_id
            prediction_batches.append(manifest.label_batch_id)
            memberships.update(
                (item, manifest.label_batch_id)
                for item in prediction_membership_sha256s
            )
            self._audit_events[manifest.organization_id].append(event)
            return manifest

    def register_artifact_orphans(
        self,
        candidates: tuple[ArtifactOrphanCandidate, ...],
        events: tuple[AuditEvent, ...],
    ) -> tuple[ArtifactOrphanCandidate, ...]:
        if not candidates or len(candidates) != len(events):
            raise ValueError("artifact orphan candidates and events must align")
        with self._lock:
            for candidate, event in zip(candidates, events, strict=True):
                if (
                    event.organization_id != candidate.organization_id
                    or event.resource_id != candidate.orphan_id
                ):
                    raise ValueError("artifact orphan event does not match candidate")
                orphans = self._artifact_orphans[candidate.organization_id][
                    candidate.project_id
                ]
                by_uri = self._artifact_orphan_by_uri[candidate.organization_id][
                    candidate.project_id
                ]
                existing_id = by_uri.get(candidate.artifact_uri)
                existing = orphans.get(candidate.orphan_id)
                if existing_id is not None:
                    existing = orphans.get(existing_id)
                if existing is not None:
                    if existing != candidate:
                        raise ArtifactOrphanConflictError(candidate.orphan_id)
                    continue
                orphans[candidate.orphan_id] = candidate
                by_uri[candidate.artifact_uri] = candidate.orphan_id
                self._audit_events[candidate.organization_id].append(event)
            return candidates

    def list_eligible_artifact_orphans(
        self,
        organization_id: str,
        project_id: str,
        *,
        delete_before: datetime,
        limit: int,
    ) -> list[ArtifactOrphanCandidate]:
        if limit < 1 or limit > 1000:
            raise ValueError("artifact orphan sweep limit is invalid")
        with self._lock:
            resolved = self._artifact_orphan_resolutions[organization_id][project_id]
            candidates = [
                candidate
                for candidate in self._artifact_orphans[organization_id][
                    project_id
                ].values()
                if candidate.orphan_id not in resolved
                and candidate.delete_after <= delete_before
            ]
            return sorted(
                candidates,
                key=lambda item: (item.delete_after, item.orphan_id),
            )[:limit]

    def artifact_reference_exists(
        self, candidate: ArtifactOrphanCandidate
    ) -> bool:
        with self._lock:
            batches = self._delayed_label_batches[candidate.organization_id][
                candidate.project_id
            ].values()
            return any(
                candidate.artifact_uri
                in {item.label_artifact.uri, item.manifest_uri}
                for item in batches
            )

    def resolve_artifact_orphan(
        self,
        resolution: ArtifactOrphanResolution,
        event: AuditEvent,
    ) -> ArtifactOrphanResolution:
        with self._lock:
            candidate = self._artifact_orphans[resolution.organization_id][
                resolution.project_id
            ].get(resolution.orphan_id)
            if (
                candidate is None
                or contract_fingerprint(candidate) != resolution.candidate_sha256
                or event.organization_id != resolution.organization_id
                or event.resource_id != resolution.resolution_id
            ):
                raise ArtifactOrphanConflictError(resolution.orphan_id)
            resolutions = self._artifact_orphan_resolutions[
                resolution.organization_id
            ][resolution.project_id]
            existing = resolutions.get(resolution.orphan_id)
            if existing is not None:
                if existing != resolution:
                    raise ArtifactOrphanConflictError(resolution.orphan_id)
                return existing
            resolutions[resolution.orphan_id] = resolution
            self._audit_events[resolution.organization_id].append(event)
            return resolution

    def get_monitoring_report_by_key(
        self,
        organization_id: str,
        project_id: str,
        idempotency_key: str,
    ) -> MonitoringReportManifest | None:
        with self._lock:
            report_id = self._monitoring_report_keys[organization_id][project_id].get(
                idempotency_key
            )
            if report_id is None:
                return None
            return self._monitoring_reports[organization_id][project_id].get(report_id)

    def get_monitoring_report(
        self,
        organization_id: str,
        project_id: str,
        monitoring_report_id: str,
    ) -> MonitoringReportManifest | None:
        with self._lock:
            return self._monitoring_reports[organization_id][project_id].get(
                monitoring_report_id
            )

    def list_monitoring_reports(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[MonitoringReportManifest]:
        with self._lock:
            return sorted(
                self._monitoring_reports[organization_id][project_id].values(),
                key=lambda item: (item.created_at, item.monitoring_report_id),
                reverse=True,
            )

    def publish_monitoring_report(
        self,
        manifest: MonitoringReportManifest,
        event: AuditEvent,
    ) -> MonitoringReportManifest:
        with self._lock:
            labels = self._delayed_label_batches[manifest.organization_id][
                manifest.project_id
            ]
            label = labels.get(manifest.label_batch_id)
            label_chain_valid = len(manifest.label_batch_ids) == len(
                manifest.label_manifest_sha256s
            ) and all(
                (
                    retained := labels.get(label_batch_id)
                ) is not None
                and contract_fingerprint(retained) == fingerprint
                and retained.batch_job_id == manifest.batch_job_id
                for label_batch_id, fingerprint in zip(
                    manifest.label_batch_ids,
                    manifest.label_manifest_sha256s,
                    strict=True,
                )
            )
            if (
                label is None
                or contract_fingerprint(label) != manifest.label_manifest_sha256
                or label.batch_job_id != manifest.batch_job_id
                or not label_chain_valid
                or event.organization_id != manifest.organization_id
            ):
                raise MonitoringReportConflictError(manifest.label_batch_id)
            reports = self._monitoring_reports[manifest.organization_id][
                manifest.project_id
            ]
            keys = self._monitoring_report_keys[manifest.organization_id][
                manifest.project_id
            ]
            by_label = self._monitoring_report_by_label[manifest.organization_id][
                manifest.project_id
            ]
            existing_ids = {
                manifest.monitoring_report_id,
                keys.get(manifest.idempotency_key),
                by_label.get(manifest.label_batch_id),
            }
            for report_id in existing_ids:
                if report_id is None:
                    continue
                existing = reports.get(report_id)
                if existing is not None:
                    if existing != manifest:
                        raise MonitoringReportConflictError(report_id)
                    return existing
            reports[manifest.monitoring_report_id] = manifest
            keys[manifest.idempotency_key] = manifest.monitoring_report_id
            by_label[manifest.label_batch_id] = manifest.monitoring_report_id
            self._audit_events[manifest.organization_id].append(event)
            return manifest

    def get_monitoring_alert_evaluation_by_key(
        self,
        organization_id: str,
        project_id: str,
        idempotency_key: str,
    ) -> MonitoringAlertEvaluationManifest | None:
        with self._lock:
            evaluation_id = self._monitoring_alert_evaluation_keys[
                organization_id
            ][project_id].get(idempotency_key)
            if evaluation_id is None:
                return None
            return self._monitoring_alert_evaluations[organization_id][
                project_id
            ].get(evaluation_id)

    def get_monitoring_alert_evaluation(
        self,
        organization_id: str,
        project_id: str,
        evaluation_id: str,
    ) -> MonitoringAlertEvaluationManifest | None:
        with self._lock:
            return self._monitoring_alert_evaluations[organization_id][
                project_id
            ].get(evaluation_id)

    def get_monitoring_alert_evaluation_by_proposal(
        self,
        organization_id: str,
        project_id: str,
        proposal_id: str,
    ) -> MonitoringAlertEvaluationManifest | None:
        with self._lock:
            evaluation_id = self._monitoring_alert_evaluation_by_proposal[
                organization_id
            ][project_id].get(proposal_id)
            if evaluation_id is None:
                return None
            return self._monitoring_alert_evaluations[organization_id][
                project_id
            ].get(evaluation_id)

    def list_monitoring_alert_evaluations(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[MonitoringAlertEvaluationManifest]:
        with self._lock:
            return sorted(
                self._monitoring_alert_evaluations[organization_id][
                    project_id
                ].values(),
                key=lambda item: (item.evaluated_at, item.evaluation_id),
                reverse=True,
            )

    def publish_monitoring_alert_evaluation(
        self,
        manifest: MonitoringAlertEvaluationManifest,
        events: list[AuditEvent],
    ) -> MonitoringAlertEvaluationManifest:
        with self._lock:
            report = self._monitoring_reports[manifest.organization_id][
                manifest.project_id
            ].get(manifest.monitoring_report_id)
            design = self._prediction_designs[manifest.organization_id][
                manifest.project_id
            ].get(manifest.plan_id)
            if (
                report is None
                or design is None
                or contract_fingerprint(report) != manifest.monitoring_report_sha256
                or design.plan_sha256 != manifest.plan_sha256
                or any(item.organization_id != manifest.organization_id for item in events)
            ):
                raise MonitoringAlertConflictError(manifest.evaluation_id)
            evaluations = self._monitoring_alert_evaluations[
                manifest.organization_id
            ][manifest.project_id]
            keys = self._monitoring_alert_evaluation_keys[
                manifest.organization_id
            ][manifest.project_id]
            by_report = self._monitoring_alert_evaluation_by_report[
                manifest.organization_id
            ][manifest.project_id]
            by_proposal = self._monitoring_alert_evaluation_by_proposal[
                manifest.organization_id
            ][manifest.project_id]
            proposal = manifest.retraining_proposal
            existing_ids = {
                manifest.evaluation_id,
                keys.get(manifest.idempotency_key),
                by_report.get(manifest.monitoring_report_id),
                (
                    by_proposal.get(proposal.proposal_id)
                    if proposal is not None
                    else None
                ),
            }
            for evaluation_id in existing_ids:
                if evaluation_id is None:
                    continue
                existing = evaluations.get(evaluation_id)
                if existing is not None:
                    if existing != manifest:
                        raise MonitoringAlertConflictError(evaluation_id)
                    return existing
            evaluations[manifest.evaluation_id] = manifest
            keys[manifest.idempotency_key] = manifest.evaluation_id
            by_report[manifest.monitoring_report_id] = manifest.evaluation_id
            if proposal is not None:
                by_proposal[proposal.proposal_id] = manifest.evaluation_id
            self._audit_events[manifest.organization_id].extend(events)
            return manifest

    def get_retraining_comparison_by_key(
        self,
        organization_id: str,
        project_id: str,
        idempotency_key: str,
    ) -> RetrainingCandidateComparisonManifest | None:
        with self._lock:
            comparison_id = self._retraining_comparison_keys[organization_id][
                project_id
            ].get(idempotency_key)
            if comparison_id is None:
                return None
            return self._retraining_comparisons[organization_id][project_id].get(
                comparison_id
            )

    def get_retraining_comparison(
        self,
        organization_id: str,
        project_id: str,
        comparison_id: str,
    ) -> RetrainingCandidateComparisonManifest | None:
        with self._lock:
            return self._retraining_comparisons[organization_id][project_id].get(
                comparison_id
            )

    def get_retraining_comparison_by_proposal(
        self,
        organization_id: str,
        project_id: str,
        proposal_id: str,
    ) -> RetrainingCandidateComparisonManifest | None:
        with self._lock:
            comparison_id = self._retraining_comparison_by_proposal[
                organization_id
            ][project_id].get(proposal_id)
            if comparison_id is None:
                return None
            return self._retraining_comparisons[organization_id][project_id].get(
                comparison_id
            )

    def list_retraining_comparisons(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[RetrainingCandidateComparisonManifest]:
        with self._lock:
            return sorted(
                self._retraining_comparisons[organization_id][project_id].values(),
                key=lambda item: (item.created_at, item.comparison_id),
                reverse=True,
            )

    def publish_retraining_comparison(
        self,
        manifest: RetrainingCandidateComparisonManifest,
        events: list[AuditEvent],
    ) -> RetrainingCandidateComparisonManifest:
        with self._lock:
            evaluation = self.get_monitoring_alert_evaluation_by_proposal(
                manifest.organization_id,
                manifest.project_id,
                manifest.proposal_id,
            )
            report = self._monitoring_reports[manifest.organization_id][
                manifest.project_id
            ].get(manifest.comparison_window_id)
            if (
                evaluation is None
                or report is None
                or contract_fingerprint(report) != manifest.comparison_window_sha256
                or any(item.organization_id != manifest.organization_id for item in events)
            ):
                raise RetrainingComparisonConflictError(manifest.comparison_id)
            comparisons = self._retraining_comparisons[manifest.organization_id][
                manifest.project_id
            ]
            keys = self._retraining_comparison_keys[manifest.organization_id][
                manifest.project_id
            ]
            by_proposal = self._retraining_comparison_by_proposal[
                manifest.organization_id
            ][manifest.project_id]
            existing_ids = {
                manifest.comparison_id,
                keys.get(manifest.authorization.idempotency_key),
                by_proposal.get(manifest.proposal_id),
            }
            for comparison_id in existing_ids:
                if comparison_id is None:
                    continue
                existing = comparisons.get(comparison_id)
                if existing is not None:
                    if existing != manifest:
                        raise RetrainingComparisonConflictError(comparison_id)
                    return existing
            comparisons[manifest.comparison_id] = manifest
            keys[manifest.authorization.idempotency_key] = manifest.comparison_id
            by_proposal[manifest.proposal_id] = manifest.comparison_id
            self._audit_events[manifest.organization_id].extend(events)
            return manifest

    def get_retrained_candidate_by_key(
        self,
        organization_id: str,
        project_id: str,
        idempotency_key: str,
    ) -> RetrainedChallengerCandidate | None:
        with self._lock:
            candidate_id = self._retrained_candidate_keys[organization_id][
                project_id
            ].get(idempotency_key)
            if candidate_id is None:
                return None
            return self._retrained_candidates[organization_id][project_id].get(
                candidate_id
            )

    def get_retrained_candidate_by_comparison(
        self,
        organization_id: str,
        project_id: str,
        comparison_id: str,
    ) -> RetrainedChallengerCandidate | None:
        with self._lock:
            candidate_id = self._retrained_candidate_by_comparison[organization_id][
                project_id
            ].get(comparison_id)
            if candidate_id is None:
                return None
            return self._retrained_candidates[organization_id][project_id].get(
                candidate_id
            )

    def get_retrained_candidate_acceptance_transition(
        self,
        organization_id: str,
        project_id: str,
        model_version_id: str,
    ) -> RetrainedCandidateAcceptanceTransition | None:
        with self._lock:
            return self._retrained_acceptance_transitions[organization_id][
                project_id
            ].get(model_version_id)

    def publish_retrained_candidate(
        self,
        candidate: RetrainedChallengerCandidate,
        events: list[AuditEvent],
    ) -> RetrainedChallengerCandidate:
        with self._lock:
            comparison = self._retraining_comparisons[candidate.organization_id][
                candidate.project_id
            ].get(candidate.comparison_id)
            if (
                comparison is None
                or comparison != candidate.comparison
                or any(
                    event.organization_id != candidate.organization_id
                    for event in events
                )
            ):
                raise RetrainedCandidateConflictError(candidate.candidate_id)
            candidates = self._retrained_candidates[candidate.organization_id][
                candidate.project_id
            ]
            keys = self._retrained_candidate_keys[candidate.organization_id][
                candidate.project_id
            ]
            by_comparison = self._retrained_candidate_by_comparison[
                candidate.organization_id
            ][candidate.project_id]
            existing_ids = {
                candidate.candidate_id,
                keys.get(candidate.idempotency_key),
                by_comparison.get(candidate.comparison_id),
            }
            for candidate_id in existing_ids:
                if candidate_id is None:
                    continue
                existing = candidates.get(candidate_id)
                if existing is not None:
                    if existing != candidate:
                        raise RetrainedCandidateConflictError(candidate_id)
                    return existing
            candidates[candidate.candidate_id] = candidate
            keys[candidate.idempotency_key] = candidate.candidate_id
            by_comparison[candidate.comparison_id] = candidate.candidate_id
            self._model_states[candidate.organization_id][candidate.project_id][
                candidate.model_version_id
            ] = candidate.model_state
            self._audit_events[candidate.organization_id].extend(events)
            return candidate

    def append_retrained_candidate_acceptance_decision(
        self,
        decision: ApprovalDecision,
        decision_event: AuditEvent,
        transition: RetrainedCandidateAcceptanceTransition | None,
        transition_event: AuditEvent | None,
    ) -> ApprovalDecision:
        with self._lock:
            if (transition is None) != (transition_event is None):
                raise ValueError(
                    "transition evidence and audit event must be supplied together"
                )
            decisions = self._approval_decisions[decision.organization_id][
                decision.approval_id
            ]
            existing = decisions.get(decision.decided_by)
            if existing is not None:
                if existing != decision:
                    raise RetrainedCandidateConflictError(decision.decided_by)
                return existing
            candidate = next(
                (
                    item
                    for item in self._retrained_candidates[decision.organization_id][
                        decision.project_id
                    ].values()
                    if item.approval_request.approval_id == decision.approval_id
                ),
                None,
            )
            states = self._model_states[decision.organization_id][decision.project_id]
            if (
                candidate is None
                or states.get(candidate.model_version_id)
                != ModelVersionState.CANDIDATE
            ):
                raise RetrainedCandidateConflictError(decision.approval_id)
            if transition is not None:
                existing_transition = self._retrained_acceptance_transitions[
                    decision.organization_id
                ][decision.project_id].get(transition.model_version_id)
                if (
                    transition.model_version_id != candidate.model_version_id
                    or existing_transition is not None
                ):
                    raise RetrainedCandidateConflictError(transition.model_version_id)
            decisions[decision.decided_by] = decision
            self._audit_events[decision.organization_id].append(decision_event)
            if transition is not None:
                assert transition_event is not None
                states[transition.model_version_id] = transition.to_state
                self._retrained_acceptance_transitions[decision.organization_id][
                    decision.project_id
                ][transition.model_version_id] = transition
                self._audit_events[decision.organization_id].append(transition_event)
            return decision

    def get_retrained_model_package_by_model(
        self,
        organization_id: str,
        project_id: str,
        model_version_id: str,
    ) -> RetrainedModelPackageManifest | None:
        with self._lock:
            deployment_id = self._retrained_model_package_by_model[organization_id][
                project_id
            ].get(model_version_id)
            if deployment_id is None:
                return None
            return self._retrained_model_packages[organization_id][project_id].get(
                deployment_id
            )

    def get_retrained_model_package(
        self,
        organization_id: str,
        project_id: str,
        deployment_id: str,
    ) -> RetrainedModelPackageManifest | None:
        with self._lock:
            return self._retrained_model_packages[organization_id][project_id].get(
                deployment_id
            )

    def list_retrained_model_packages(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[RetrainedModelPackageManifest]:
        with self._lock:
            return sorted(
                self._retrained_model_packages[organization_id][project_id].values(),
                key=lambda item: (item.created_at, item.deployment_id),
                reverse=True,
            )

    def publish_retrained_model_package(
        self,
        manifest: RetrainedModelPackageManifest,
        event: AuditEvent,
        idempotency_key: str,
    ) -> RetrainedModelPackageManifest:
        with self._lock:
            if (
                self._model_states[manifest.organization_id][manifest.project_id].get(
                    manifest.model_version_id
                )
                != ModelVersionState.ACCEPTED
            ):
                raise RetrainedModelPackageConflictError(manifest.model_version_id)
            candidate = self._retrained_candidates[manifest.organization_id][
                manifest.project_id
            ].get(manifest.candidate_id)
            transition = self._retrained_acceptance_transitions[
                manifest.organization_id
            ][manifest.project_id].get(manifest.model_version_id)
            incumbent = self._model_packages[manifest.organization_id][
                manifest.project_id
            ].get(manifest.incumbent_package.deployment_id)
            if (
                candidate != manifest.candidate
                or transition != manifest.acceptance_transition
                or incumbent != manifest.incumbent_package
                or event.organization_id != manifest.organization_id
            ):
                raise RetrainedModelPackageConflictError(manifest.deployment_id)
            packages = self._retrained_model_packages[manifest.organization_id][
                manifest.project_id
            ]
            model_index = self._retrained_model_package_by_model[
                manifest.organization_id
            ][manifest.project_id]
            keys = self._retrained_model_package_keys[manifest.organization_id][
                manifest.project_id
            ]
            existing_ids = {
                manifest.deployment_id,
                model_index.get(manifest.model_version_id),
                keys.get(idempotency_key),
            }
            for deployment_id in existing_ids:
                if deployment_id is None:
                    continue
                existing = packages.get(deployment_id)
                if existing is not None:
                    if existing != manifest:
                        raise RetrainedModelPackageConflictError(deployment_id)
                    return existing
            packages[manifest.deployment_id] = manifest
            model_index[manifest.model_version_id] = manifest.deployment_id
            keys[idempotency_key] = manifest.deployment_id
            self._audit_events[manifest.organization_id].append(event)
            return manifest

    def append_audit_event(self, event: AuditEvent) -> AuditEvent:
        with self._lock:
            existing = next(
                (
                    item
                    for item in self._audit_events[event.organization_id]
                    if item.id == event.id
                ),
                None,
            )
            if existing is not None:
                if existing != event:
                    raise BatchExecutionConflictError(event.id)
                return existing
            self._audit_events[event.organization_id].append(event)
            return event

    def list_audit_events(self, organization_id: str) -> list[AuditEvent]:
        with self._lock:
            return list(self._audit_events[organization_id])


repository = InMemoryRepository()


@lru_cache(maxsize=2)
def _configured_repository(database_url: str) -> Repository:
    if not database_url:
        return repository

    from nunmai_api.postgres_repository import PostgresRepository

    return PostgresRepository(database_url)


def get_repository() -> Repository:
    """Select persistence from environment without coupling routes to an adapter."""

    return _configured_repository(os.getenv("NUNMAI_DATABASE_URL", "").strip())
