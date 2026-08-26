"""Durable batch submission, retry, execution, and cancellation coordination."""

from collections.abc import Callable
from datetime import UTC, datetime
import hashlib

from nunmai_adapters.artifacts import (
    ArtifactConflictError,
    ArtifactStore,
    ArtifactStoreError,
)
from nunmai_adapters.batch_prediction import BatchPredictionRuntime
from nunmai_adapters.orchestration import (
    BatchOrchestrator,
    OrchestrationError,
)
from nunmai_api.baseline_service import SERVICE_ACTOR_ID
from nunmai_api.batch_prediction_service import (
    BatchPredictionError,
    BatchPredictionService,
)
from nunmai_api.models import AuditEvent
from nunmai_api.repository import (
    BatchExecutionConflictError,
    Repository,
)
from nunmai_contracts.batch_execution import (
    BatchAttemptTransition,
    BatchExecutionState,
    BatchOrchestrationCommand,
    BatchPredictionJob,
    BatchPredictionSubmission,
    OrchestrationRunState,
    build_batch_prediction_job,
)
from nunmai_contracts.governance import (
    AuditAction,
    AuditOutcome,
    ResourceType,
    audit_payload_fingerprint,
)
from nunmai_contracts.identifiers import idempotent_id
from nunmai_contracts.model_package import ModelPackageManifest
from nunmai_contracts.source_snapshot import contract_fingerprint


def _utc_now() -> datetime:
    return datetime.now(UTC)


class BatchExecutionPolicyError(ValueError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


_TRANSITION_ACTIONS = {
    BatchExecutionState.SUBMITTED: AuditAction.BATCH_PREDICTION_SUBMITTED,
    BatchExecutionState.QUEUED: AuditAction.BATCH_PREDICTION_QUEUED,
    BatchExecutionState.RUNNING: AuditAction.BATCH_PREDICTION_STARTED,
    BatchExecutionState.CANCELLATION_REQUESTED: (
        AuditAction.BATCH_PREDICTION_CANCELLATION_REQUESTED
    ),
    BatchExecutionState.SUCCEEDED: AuditAction.BATCH_PREDICTION_COMPLETED,
    BatchExecutionState.FAILED: AuditAction.BATCH_PREDICTION_FAILED,
    BatchExecutionState.CANCELLED: AuditAction.BATCH_PREDICTION_CANCELLED,
}


class BatchExecutionCoordinator:
    version = "batch-execution-v1"

    def __init__(
        self,
        repository: Repository,
        artifact_store: ArtifactStore,
        runtime: BatchPredictionRuntime,
        orchestrator: BatchOrchestrator,
        *,
        clock: Callable[[], datetime] = _utc_now,
        service_actor_id: str = SERVICE_ACTOR_ID,
    ) -> None:
        self.repository = repository
        self.artifact_store = artifact_store
        self.runtime = runtime
        self.orchestrator = orchestrator
        self.clock = clock
        self.service_actor_id = service_actor_id

    def get_job(
        self,
        organization_id: str,
        project_id: str,
        batch_job_id: str,
    ) -> BatchPredictionJob | None:
        submission = self.repository.get_batch_submission(
            organization_id,
            project_id,
            batch_job_id,
        )
        if submission is None:
            return None
        return build_batch_prediction_job(
            submission,
            self.repository.list_batch_attempt_transitions(
                organization_id,
                project_id,
                batch_job_id,
            ),
            self.repository.get_batch_prediction(
                organization_id,
                project_id,
                batch_job_id,
            ),
        )

    def list_jobs(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[BatchPredictionJob]:
        return [
            build_batch_prediction_job(
                submission,
                self.repository.list_batch_attempt_transitions(
                    organization_id,
                    project_id,
                    submission.batch_job_id,
                ),
                self.repository.get_batch_prediction(
                    organization_id,
                    project_id,
                    submission.batch_job_id,
                ),
            )
            for submission in self.repository.list_batch_submissions(
                organization_id,
                project_id,
            )
        ]

    def submit(
        self,
        *,
        package: ModelPackageManifest,
        raw_csv: bytes,
        entity_key_column: str,
        event_time_column: str | None,
        requested_by: str,
        correlation_id: str,
        idempotency_key: str,
    ) -> BatchPredictionJob:
        retained = self.repository.get_batch_submission_by_key(
            package.organization_id,
            package.project_id,
            idempotency_key,
        )
        prediction_service = BatchPredictionService(
            self.artifact_store,
            self.runtime,
            clock=self.clock,
            created_by=self.service_actor_id,
        )
        submission = prediction_service.stage_submission(
            package=package,
            raw_csv=raw_csv,
            entity_key_column=entity_key_column,
            event_time_column=event_time_column,
            requested_by=requested_by,
            submitted_at=self.clock(),
            correlation_id=correlation_id,
            idempotency_key=idempotency_key,
            retained=retained,
        )
        if retained is None:
            transition = self._new_transition(
                submission=submission,
                attempt_number=1,
                sequence=1,
                state=BatchExecutionState.SUBMITTED,
                actor_id=requested_by,
                retry_of_attempt_id=None,
            )
            event = self._transition_event(
                submission,
                transition,
                previous_event_id=idempotent_id(
                    "aud", submission.deployment_id, "packaged"
                ),
            )
            try:
                self.repository.publish_batch_submission(submission, transition, event)
            except BatchExecutionConflictError:
                raced = self.repository.get_batch_submission_by_key(
                    package.organization_id,
                    package.project_id,
                    idempotency_key,
                )
                if raced != submission:
                    raise
                submission = raced
        job = self._required_job(submission)
        if job.state == BatchExecutionState.SUBMITTED:
            return self._orchestrate(submission, job.attempts[-1])
        return job

    def retry(
        self,
        *,
        organization_id: str,
        project_id: str,
        batch_job_id: str,
        requested_by: str,
        correlation_id: str,
        rationale: str,
    ) -> BatchPredictionJob:
        job = self.get_job(organization_id, project_id, batch_job_id)
        if job is None:
            raise BatchExecutionPolicyError("batch_job_not_found")
        if not job.retry_permitted:
            self._append_denied_event(
                job.submission,
                action=AuditAction.BATCH_PREDICTION_RETRY_REQUESTED,
                actor_id=requested_by,
                correlation_id=correlation_id,
                reason_code="batch_retry_not_permitted",
            )
            raise BatchExecutionPolicyError("batch_retry_not_permitted")
        previous_attempt = job.attempts[-1]
        attempt_number = previous_attempt.attempt_number + 1
        transition = self._new_transition(
            submission=job.submission,
            attempt_number=attempt_number,
            sequence=1,
            state=BatchExecutionState.SUBMITTED,
            actor_id=requested_by,
            retry_of_attempt_id=previous_attempt.attempt_id,
            rationale_sha256=hashlib.sha256(rationale.encode("utf-8")).hexdigest(),
            occurred_at=self.clock(),
        )
        event = self._transition_event(
            job.submission,
            transition,
            action=AuditAction.BATCH_PREDICTION_RETRY_REQUESTED,
            previous_event_id=self._event_id(previous_attempt.transitions[-1]),
        )
        self.repository.append_batch_attempt_transition(transition, event)
        return self._orchestrate(
            job.submission,
            self._required_job(job.submission).attempts[-1],
        )

    def cancel(
        self,
        *,
        organization_id: str,
        project_id: str,
        batch_job_id: str,
        requested_by: str,
        correlation_id: str,
        rationale: str,
    ) -> BatchPredictionJob:
        job = self.get_job(organization_id, project_id, batch_job_id)
        if job is None:
            raise BatchExecutionPolicyError("batch_job_not_found")
        if not job.cancellation_permitted:
            self._append_denied_event(
                job.submission,
                action=AuditAction.BATCH_PREDICTION_CANCELLATION_REQUESTED,
                actor_id=requested_by,
                correlation_id=correlation_id,
                reason_code="batch_cancellation_not_permitted",
            )
            raise BatchExecutionPolicyError("batch_cancellation_not_permitted")
        attempt = job.attempts[-1]
        latest = attempt.transitions[-1]
        requested = self._new_transition(
            submission=job.submission,
            attempt_number=attempt.attempt_number,
            sequence=latest.sequence + 1,
            state=BatchExecutionState.CANCELLATION_REQUESTED,
            actor_id=requested_by,
            retry_of_attempt_id=attempt.retry_of_attempt_id,
            orchestrator_run_id=attempt.orchestrator_run_id,
            rationale_sha256=hashlib.sha256(rationale.encode("utf-8")).hexdigest(),
            occurred_at=self.clock(),
        )
        self.repository.append_batch_attempt_transition(
            requested,
            self._transition_event(
                job.submission,
                requested,
                previous_event_id=self._event_id(latest),
            ),
        )
        if attempt.orchestrator_run_id is None:
            return self._finish_cancelled(job.submission, requested)
        try:
            self.orchestrator.cancel(attempt.orchestrator_run_id)
        except OrchestrationError as exc:
            self._append_failure_event(
                job.submission,
                action=AuditAction.BATCH_PREDICTION_CANCELLATION_REQUESTED,
                actor_id=self.service_actor_id,
                correlation_id=correlation_id,
                reason_code=exc.code,
                previous_event_id=self._event_id(requested),
            )
            raise BatchExecutionPolicyError(exc.code) from exc
        if attempt.orchestrator_run_id.startswith("inline:"):
            return self._finish_cancelled(job.submission, requested)
        return self._required_job(job.submission)

    def reconcile(
        self,
        *,
        organization_id: str,
        project_id: str,
        batch_job_id: str,
    ) -> BatchPredictionJob:
        job = self.get_job(organization_id, project_id, batch_job_id)
        if job is None:
            raise BatchExecutionPolicyError("batch_job_not_found")
        attempt = job.attempts[-1]
        if attempt.orchestrator_run_id is None or job.state in {
            BatchExecutionState.SUCCEEDED,
            BatchExecutionState.FAILED,
            BatchExecutionState.CANCELLED,
        }:
            return job
        try:
            remote = self.orchestrator.get_status(attempt.orchestrator_run_id)
        except OrchestrationError as exc:
            self._append_failure_event(
                job.submission,
                action=AuditAction.BATCH_PREDICTION_STARTED,
                actor_id=self.service_actor_id,
                correlation_id=job.submission.correlation_id,
                reason_code=exc.code,
                previous_event_id=self._event_id(attempt.transitions[-1]),
            )
            raise BatchExecutionPolicyError(exc.code) from exc
        if remote == OrchestrationRunState.CANCELLED:
            if job.state != BatchExecutionState.CANCELLATION_REQUESTED:
                requested = self._new_transition(
                    submission=job.submission,
                    attempt_number=attempt.attempt_number,
                    sequence=attempt.transitions[-1].sequence + 1,
                    state=BatchExecutionState.CANCELLATION_REQUESTED,
                    actor_id=self.service_actor_id,
                    retry_of_attempt_id=attempt.retry_of_attempt_id,
                    orchestrator_run_id=attempt.orchestrator_run_id,
                )
                self.repository.append_batch_attempt_transition(
                    requested,
                    self._transition_event(
                        job.submission,
                        requested,
                        previous_event_id=self._event_id(attempt.transitions[-1]),
                    ),
                )
            else:
                requested = attempt.transitions[-1]
            return self._finish_cancelled(job.submission, requested)
        if remote == OrchestrationRunState.FAILED:
            return self._finish_failed(
                job.submission,
                self._required_job(job.submission).attempts[-1],
                "dagster_run_failed",
            )
        if remote == OrchestrationRunState.SUCCEEDED and job.state != BatchExecutionState.SUCCEEDED:
            return self._finish_failed(
                job.submission,
                self._required_job(job.submission).attempts[-1],
                "batch_worker_completion_missing",
            )
        return job

    def execute_attempt(
        self,
        *,
        organization_id: str,
        project_id: str,
        batch_job_id: str,
        attempt_id: str,
    ) -> BatchPredictionJob:
        job = self.get_job(organization_id, project_id, batch_job_id)
        if job is None or job.attempts[-1].attempt_id != attempt_id:
            raise BatchExecutionPolicyError("batch_attempt_not_found")
        attempt = job.attempts[-1]
        if attempt.state == BatchExecutionState.RUNNING:
            pass
        elif attempt.state in {
            BatchExecutionState.SUBMITTED,
            BatchExecutionState.QUEUED,
        }:
            latest = attempt.transitions[-1]
            running = self._new_transition(
                submission=job.submission,
                attempt_number=attempt.attempt_number,
                sequence=latest.sequence + 1,
                state=BatchExecutionState.RUNNING,
                actor_id=self.service_actor_id,
                retry_of_attempt_id=attempt.retry_of_attempt_id,
                orchestrator_run_id=attempt.orchestrator_run_id,
                occurred_at=self.clock(),
            )
            self.repository.append_batch_attempt_transition(
                running,
                self._transition_event(
                    job.submission,
                    running,
                    previous_event_id=self._event_id(latest),
                ),
            )
            attempt = self._required_job(job.submission).attempts[-1]
        else:
            return job
        package = self.repository.get_model_package(
            organization_id,
            project_id,
            job.submission.deployment_id,
        )
        if package is None or contract_fingerprint(package) != job.submission.package_manifest_sha256:
            return self._finish_failed(
                job.submission,
                attempt,
                "batch_package_evidence_unavailable",
            )
        service = BatchPredictionService(
            self.artifact_store,
            self.runtime,
            clock=self.clock,
            created_by=self.service_actor_id,
        )
        try:
            manifest = service.execute_staged(
                package=package,
                submission=job.submission,
                attempt_count=attempt.attempt_number,
            )
            latest = self._required_job(job.submission).attempts[-1].transitions[-1]
            succeeded = self._new_transition(
                submission=job.submission,
                attempt_number=attempt.attempt_number,
                sequence=latest.sequence + 1,
                state=BatchExecutionState.SUCCEEDED,
                actor_id=self.service_actor_id,
                retry_of_attempt_id=attempt.retry_of_attempt_id,
                orchestrator_run_id=attempt.orchestrator_run_id,
                completed_rows=manifest.output_artifact.row_count,
                occurred_at=manifest.completed_at,
            )
            self.repository.append_batch_attempt_transition(
                succeeded,
                self._transition_event(
                    job.submission,
                    succeeded,
                    evidence_sha256=contract_fingerprint(manifest),
                    previous_event_id=self._event_id(latest),
                ),
                manifest,
            )
        except (
            ArtifactConflictError,
            ArtifactStoreError,
            BatchExecutionConflictError,
            BatchPredictionError,
        ) as exc:
            code = self._safe_failure_code(exc)
            return self._finish_failed(job.submission, attempt, code)
        return self._required_job(job.submission)

    def _orchestrate(self, submission, attempt) -> BatchPredictionJob:
        command = BatchOrchestrationCommand(
            organization_id=submission.organization_id,
            project_id=submission.project_id,
            batch_job_id=submission.batch_job_id,
            attempt_id=attempt.attempt_id,
            attempt_number=attempt.attempt_number,
            correlation_id=submission.correlation_id,
        )
        try:
            handle = self.orchestrator.submit(command)
        except OrchestrationError as exc:
            return self._finish_failed(submission, attempt, exc.code)
        latest = attempt.transitions[-1]
        queued = self._new_transition(
            submission=submission,
            attempt_number=attempt.attempt_number,
            sequence=latest.sequence + 1,
            state=BatchExecutionState.QUEUED,
            actor_id=self.service_actor_id,
            retry_of_attempt_id=attempt.retry_of_attempt_id,
            orchestrator_run_id=handle.run_id,
            occurred_at=max(handle.submitted_at, latest.occurred_at),
        )
        self.repository.append_batch_attempt_transition(
            queued,
            self._transition_event(
                submission,
                queued,
                previous_event_id=self._event_id(latest),
            ),
        )
        if handle.executes_inline:
            return self.execute_attempt(
                organization_id=submission.organization_id,
                project_id=submission.project_id,
                batch_job_id=submission.batch_job_id,
                attempt_id=attempt.attempt_id,
            )
        return self._required_job(submission)

    def _finish_failed(self, submission, attempt, failure_code: str) -> BatchPredictionJob:
        latest = self._required_job(submission).attempts[-1].transitions[-1]
        failed = self._new_transition(
            submission=submission,
            attempt_number=attempt.attempt_number,
            sequence=latest.sequence + 1,
            state=BatchExecutionState.FAILED,
            actor_id=self.service_actor_id,
            retry_of_attempt_id=attempt.retry_of_attempt_id,
            orchestrator_run_id=attempt.orchestrator_run_id,
            failure_code=failure_code,
            occurred_at=self.clock(),
        )
        self.repository.append_batch_attempt_transition(
            failed,
            self._transition_event(
                submission,
                failed,
                previous_event_id=self._event_id(latest),
            ),
        )
        return self._required_job(submission)

    def _finish_cancelled(self, submission, requested) -> BatchPredictionJob:
        cancelled = self._new_transition(
            submission=submission,
            attempt_number=requested.attempt_number,
            sequence=requested.sequence + 1,
            state=BatchExecutionState.CANCELLED,
            actor_id=self.service_actor_id,
            retry_of_attempt_id=requested.retry_of_attempt_id,
            orchestrator_run_id=requested.orchestrator_run_id,
            occurred_at=self.clock(),
        )
        self.repository.append_batch_attempt_transition(
            cancelled,
            self._transition_event(
                submission,
                cancelled,
                previous_event_id=self._event_id(requested),
            ),
        )
        return self._required_job(submission)

    def _required_job(self, submission: BatchPredictionSubmission) -> BatchPredictionJob:
        job = self.get_job(
            submission.organization_id,
            submission.project_id,
            submission.batch_job_id,
        )
        if job is None:
            raise BatchExecutionConflictError(submission.batch_job_id)
        return job

    def _new_transition(
        self,
        *,
        submission: BatchPredictionSubmission,
        attempt_number: int,
        sequence: int,
        state: BatchExecutionState,
        actor_id: str,
        retry_of_attempt_id: str | None,
        orchestrator_run_id: str | None = None,
        completed_rows: int = 0,
        failure_code: str | None = None,
        rationale_sha256: str | None = None,
        occurred_at: datetime | None = None,
    ) -> BatchAttemptTransition:
        attempt_id = idempotent_id(
            "tsk", submission.batch_job_id, str(attempt_number)
        )
        return BatchAttemptTransition(
            transition_id=idempotent_id(
                "trn", attempt_id, str(sequence), state.value
            ),
            organization_id=submission.organization_id,
            project_id=submission.project_id,
            batch_job_id=submission.batch_job_id,
            attempt_id=attempt_id,
            attempt_number=attempt_number,
            sequence=sequence,
            state=state,
            occurred_at=occurred_at or self.clock(),
            actor_id=actor_id,
            retry_of_attempt_id=retry_of_attempt_id,
            orchestrator_run_id=orchestrator_run_id,
            completed_rows=completed_rows,
            failure_code=failure_code,
            rationale_sha256=rationale_sha256,
        )

    def _transition_event(
        self,
        submission: BatchPredictionSubmission,
        transition: BatchAttemptTransition,
        *,
        action: AuditAction | None = None,
        evidence_sha256: str | None = None,
        previous_event_id: str | None,
    ) -> AuditEvent:
        selected_action = action or _TRANSITION_ACTIONS[transition.state]
        outcome = (
            AuditOutcome.FAILURE
            if transition.state == BatchExecutionState.FAILED
            else AuditOutcome.SUCCESS
        )
        evidence = evidence_sha256 or contract_fingerprint(transition)
        event_id = self._event_id(transition)
        return AuditEvent(
            id=event_id,
            organization_id=submission.organization_id,
            actor_id=transition.actor_id,
            action=selected_action,
            resource_type=ResourceType.RUN,
            resource_id=submission.batch_job_id,
            resource_evidence_sha256=evidence,
            outcome=outcome,
            occurred_at=transition.occurred_at,
            correlation_id=submission.correlation_id,
            reason_code=transition.failure_code,
            policy_version=self.version,
            previous_event_id=previous_event_id,
            payload_sha256=audit_payload_fingerprint(
                event_id=event_id,
                organization_id=submission.organization_id,
                actor_id=transition.actor_id,
                action=selected_action,
                resource_type=ResourceType.RUN,
                resource_id=submission.batch_job_id,
                resource_evidence_sha256=evidence,
                outcome=outcome,
                occurred_at=transition.occurred_at,
                correlation_id=submission.correlation_id,
                reason_code=transition.failure_code,
                policy_version=self.version,
                previous_event_id=previous_event_id,
            ),
        )

    @staticmethod
    def _event_id(transition: BatchAttemptTransition) -> str:
        return idempotent_id("aud", transition.transition_id, "recorded")

    def _append_denied_event(
        self,
        submission,
        *,
        action,
        actor_id,
        correlation_id,
        reason_code,
    ) -> None:
        event_id = idempotent_id(
            "aud", submission.batch_job_id, action.value, "denied", correlation_id
        )
        occurred_at = self.clock()
        evidence = contract_fingerprint(submission)
        transitions = self.repository.list_batch_attempt_transitions(
            submission.organization_id,
            submission.project_id,
            submission.batch_job_id,
        )
        previous_event_id = self._event_id(transitions[-1]) if transitions else None
        payload_sha256 = audit_payload_fingerprint(
            event_id=event_id,
            organization_id=submission.organization_id,
            actor_id=actor_id,
            action=action,
            resource_type=ResourceType.RUN,
            resource_id=submission.batch_job_id,
            resource_evidence_sha256=evidence,
            outcome=AuditOutcome.DENIED,
            occurred_at=occurred_at,
            correlation_id=correlation_id,
            reason_code=reason_code,
            policy_version=self.version,
            previous_event_id=previous_event_id,
        )
        event = AuditEvent(
            id=event_id,
            organization_id=submission.organization_id,
            actor_id=actor_id,
            action=action,
            resource_type=ResourceType.RUN,
            resource_id=submission.batch_job_id,
            resource_evidence_sha256=evidence,
            outcome=AuditOutcome.DENIED,
            occurred_at=occurred_at,
            correlation_id=correlation_id,
            reason_code=reason_code,
            policy_version=self.version,
            previous_event_id=previous_event_id,
            payload_sha256=payload_sha256,
        )
        self.repository.append_audit_event(event)

    def _append_failure_event(
        self,
        submission,
        *,
        action,
        actor_id,
        correlation_id,
        reason_code,
        previous_event_id,
    ) -> None:
        occurred_at = self.clock()
        event_id = idempotent_id(
            "aud", submission.batch_job_id, action.value, "failure", correlation_id
        )
        evidence = contract_fingerprint(submission)
        self.repository.append_audit_event(
            AuditEvent(
                id=event_id,
                organization_id=submission.organization_id,
                actor_id=actor_id,
                action=action,
                resource_type=ResourceType.RUN,
                resource_id=submission.batch_job_id,
                resource_evidence_sha256=evidence,
                outcome=AuditOutcome.FAILURE,
                occurred_at=occurred_at,
                correlation_id=correlation_id,
                reason_code=reason_code,
                policy_version=self.version,
                previous_event_id=previous_event_id,
                payload_sha256=audit_payload_fingerprint(
                    event_id=event_id,
                    organization_id=submission.organization_id,
                    actor_id=actor_id,
                    action=action,
                    resource_type=ResourceType.RUN,
                    resource_id=submission.batch_job_id,
                    resource_evidence_sha256=evidence,
                    outcome=AuditOutcome.FAILURE,
                    occurred_at=occurred_at,
                    correlation_id=correlation_id,
                    reason_code=reason_code,
                    policy_version=self.version,
                    previous_event_id=previous_event_id,
                ),
            )
        )

    @staticmethod
    def _safe_failure_code(exc: Exception) -> str:
        if isinstance(exc, BatchPredictionError):
            return exc.blockers[0] if exc.blockers else "batch_prediction_failed"
        if isinstance(exc, ArtifactConflictError):
            return "batch_artifact_conflict"
        if isinstance(exc, ArtifactStoreError):
            return "batch_artifact_unavailable"
        if isinstance(exc, BatchExecutionConflictError):
            return "batch_execution_conflict"
        return "batch_execution_failed"
