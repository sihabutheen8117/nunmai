"""Durable orchestration and attempt evidence for batch prediction."""

from datetime import datetime
from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from nunmai_contracts.batch_prediction import BatchInputArtifact, BatchPredictionManifest
from nunmai_contracts.source_snapshot import ID, SHA256


MAX_BATCH_ATTEMPTS = 3


class StrictModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        allow_inf_nan=False,
    )


class BatchExecutionState(StrEnum):
    SUBMITTED = "submitted"
    QUEUED = "queued"
    RUNNING = "running"
    CANCELLATION_REQUESTED = "cancellation_requested"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


TERMINAL_BATCH_STATES = {
    BatchExecutionState.SUCCEEDED,
    BatchExecutionState.FAILED,
    BatchExecutionState.CANCELLED,
}


class BatchPredictionSubmission(StrictModel):
    """Immutable request evidence published before orchestration is contacted."""

    schema_version: Literal["1.0.0"] = "1.0.0"
    batch_job_id: str = Field(pattern=rf"^run_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    deployment_id: str = Field(pattern=rf"^dep_{ID}$")
    model_version_id: str = Field(pattern=rf"^mdl_{ID}$")
    package_manifest_sha256: str = Field(pattern=SHA256)
    input_artifact: BatchInputArtifact
    requested_by: str = Field(pattern=rf"^(usr|svc)_{ID}$")
    submitted_at: datetime
    correlation_id: str = Field(min_length=1, max_length=120)
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9._:-]{16,200}$")
    max_attempts: Literal[3] = MAX_BATCH_ATTEMPTS
    raw_rows_logged: Literal[False] = False

    @model_validator(mode="after")
    def validate_submission(self) -> Self:
        if self.submitted_at.tzinfo is None:
            raise ValueError("batch submission timestamp must be timezone-aware")
        expected_uri = (
            f"nunmai://tenants/{self.organization_id}/projects/{self.project_id}/"
            f"predictions/batches/{self.batch_job_id}/input.csv"
        )
        if self.input_artifact.uri != expected_uri:
            raise ValueError("batch submission input URI is not canonical")
        return self


class BatchAttemptTransition(StrictModel):
    """One append-only transition for one execution attempt."""

    schema_version: Literal["1.0.0"] = "1.0.0"
    transition_id: str = Field(pattern=rf"^trn_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    batch_job_id: str = Field(pattern=rf"^run_{ID}$")
    attempt_id: str = Field(pattern=rf"^tsk_{ID}$")
    attempt_number: int = Field(ge=1, le=MAX_BATCH_ATTEMPTS)
    sequence: int = Field(ge=1, le=8)
    state: BatchExecutionState
    occurred_at: datetime
    actor_id: str = Field(pattern=rf"^(usr|svc)_{ID}$")
    retry_of_attempt_id: str | None = Field(default=None, pattern=rf"^tsk_{ID}$")
    orchestrator_run_id: str | None = Field(default=None, min_length=1, max_length=200)
    completed_rows: int = Field(default=0, ge=0, le=50_000)
    failure_code: str | None = Field(
        default=None,
        pattern=r"^[a-z][a-z0-9_.-]{1,79}$",
    )
    rationale_sha256: str | None = Field(default=None, pattern=SHA256)

    @model_validator(mode="after")
    def validate_transition(self) -> Self:
        if self.occurred_at.tzinfo is None:
            raise ValueError("batch attempt timestamp must be timezone-aware")
        if self.attempt_number == 1 and self.retry_of_attempt_id is not None:
            raise ValueError("the first attempt cannot reference a retry parent")
        if self.attempt_number > 1 and self.retry_of_attempt_id is None:
            raise ValueError("a retry attempt must reference the previous attempt")
        if self.state == BatchExecutionState.QUEUED and self.orchestrator_run_id is None:
            raise ValueError("a queued attempt requires an orchestrator run ID")
        if self.state == BatchExecutionState.FAILED:
            if self.failure_code is None:
                raise ValueError("a failed attempt requires a safe failure code")
        elif self.failure_code is not None:
            raise ValueError("only a failed attempt may carry a failure code")
        if self.state == BatchExecutionState.SUCCEEDED and self.completed_rows == 0:
            raise ValueError("a succeeded attempt must retain completed rows")
        if self.state != BatchExecutionState.SUCCEEDED and self.completed_rows != 0:
            raise ValueError("only a succeeded attempt may retain completed rows")
        rationale_required = self.state == BatchExecutionState.CANCELLATION_REQUESTED or (
            self.state == BatchExecutionState.SUBMITTED and self.attempt_number > 1
        )
        if rationale_required != (self.rationale_sha256 is not None):
            raise ValueError("retry and cancellation transitions require rationale evidence")
        return self


_ALLOWED_ATTEMPT_TRANSITIONS: dict[BatchExecutionState, set[BatchExecutionState]] = {
    BatchExecutionState.SUBMITTED: {
        BatchExecutionState.QUEUED,
        BatchExecutionState.RUNNING,
        BatchExecutionState.CANCELLATION_REQUESTED,
        BatchExecutionState.FAILED,
    },
    BatchExecutionState.QUEUED: {
        BatchExecutionState.RUNNING,
        BatchExecutionState.CANCELLATION_REQUESTED,
        BatchExecutionState.FAILED,
    },
    BatchExecutionState.RUNNING: {
        BatchExecutionState.CANCELLATION_REQUESTED,
        BatchExecutionState.SUCCEEDED,
        BatchExecutionState.FAILED,
    },
    BatchExecutionState.CANCELLATION_REQUESTED: {
        BatchExecutionState.CANCELLED,
        BatchExecutionState.FAILED,
    },
    BatchExecutionState.SUCCEEDED: set(),
    BatchExecutionState.FAILED: set(),
    BatchExecutionState.CANCELLED: set(),
}


class BatchPredictionAttempt(StrictModel):
    attempt_id: str = Field(pattern=rf"^tsk_{ID}$")
    attempt_number: int = Field(ge=1, le=MAX_BATCH_ATTEMPTS)
    retry_of_attempt_id: str | None = Field(default=None, pattern=rf"^tsk_{ID}$")
    state: BatchExecutionState
    orchestrator_run_id: str | None = Field(default=None, min_length=1, max_length=200)
    failure_code: str | None = Field(
        default=None,
        pattern=r"^[a-z][a-z0-9_.-]{1,79}$",
    )
    transitions: list[BatchAttemptTransition] = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def validate_attempt(self) -> Self:
        first = self.transitions[0]
        if first.state != BatchExecutionState.SUBMITTED:
            raise ValueError("an attempt must start in submitted state")
        if [item.sequence for item in self.transitions] != list(
            range(1, len(self.transitions) + 1)
        ):
            raise ValueError("attempt transition sequence is not contiguous")
        if any(
            item.attempt_id != self.attempt_id
            or item.attempt_number != self.attempt_number
            or item.retry_of_attempt_id != self.retry_of_attempt_id
            for item in self.transitions
        ):
            raise ValueError("attempt transition identity is inconsistent")
        states = [item.state for item in self.transitions]
        for previous, current in zip(states, states[1:], strict=False):
            if current not in _ALLOWED_ATTEMPT_TRANSITIONS[previous]:
                raise ValueError("attempt lifecycle transition is not allowed")
        times = [item.occurred_at for item in self.transitions]
        if times != sorted(times):
            raise ValueError("attempt transition timestamps are not chronological")
        run_ids = {
            item.orchestrator_run_id
            for item in self.transitions
            if item.orchestrator_run_id is not None
        }
        if len(run_ids) > 1:
            raise ValueError("orchestrator run ID changed within an attempt")
        expected_run_id = next(iter(run_ids), None)
        if (
            self.state != states[-1]
            or self.orchestrator_run_id != expected_run_id
            or self.failure_code != self.transitions[-1].failure_code
        ):
            raise ValueError("attempt summary does not match its transitions")
        return self


class BatchPredictionJob(StrictModel):
    """Current view derived from immutable submission and transition evidence."""

    schema_version: Literal["1.0.0"] = "1.0.0"
    submission: BatchPredictionSubmission
    state: BatchExecutionState
    attempts: list[BatchPredictionAttempt] = Field(min_length=1, max_length=MAX_BATCH_ATTEMPTS)
    result: BatchPredictionManifest | None = None
    retry_permitted: bool
    cancellation_permitted: bool
    updated_at: datetime
    completed_at: datetime | None = None

    @model_validator(mode="after")
    def validate_job(self) -> Self:
        if self.updated_at.tzinfo is None or (
            self.completed_at is not None and self.completed_at.tzinfo is None
        ):
            raise ValueError("batch job timestamps must be timezone-aware")
        expected_numbers = list(range(1, len(self.attempts) + 1))
        if [item.attempt_number for item in self.attempts] != expected_numbers:
            raise ValueError("batch attempt numbers are not contiguous")
        for index, attempt in enumerate(self.attempts):
            expected_parent = None if index == 0 else self.attempts[index - 1].attempt_id
            if attempt.retry_of_attempt_id != expected_parent:
                raise ValueError("batch retry chain is inconsistent")
            if any(
                transition.batch_job_id != self.submission.batch_job_id
                or transition.organization_id != self.submission.organization_id
                or transition.project_id != self.submission.project_id
                for transition in attempt.transitions
            ):
                raise ValueError("attempt belongs to a different batch job")
        latest = self.attempts[-1]
        expected_updated = latest.transitions[-1].occurred_at
        retry_permitted = (
            latest.state in {BatchExecutionState.FAILED, BatchExecutionState.CANCELLED}
            and len(self.attempts) < self.submission.max_attempts
        )
        cancellation_permitted = latest.state in {
            BatchExecutionState.SUBMITTED,
            BatchExecutionState.QUEUED,
            BatchExecutionState.RUNNING,
        }
        expected_completed = expected_updated if latest.state in TERMINAL_BATCH_STATES else None
        if (
            self.state != latest.state
            or self.updated_at != expected_updated
            or self.retry_permitted != retry_permitted
            or self.cancellation_permitted != cancellation_permitted
            or self.completed_at != expected_completed
        ):
            raise ValueError("batch job summary does not match attempt evidence")
        if self.state == BatchExecutionState.SUCCEEDED:
            if (
                self.result is None
                or self.result.batch_job_id != self.submission.batch_job_id
                or self.result.package_manifest_sha256
                != self.submission.package_manifest_sha256
                or self.result.input_artifact != self.submission.input_artifact
                or self.result.progress.attempt_count != len(self.attempts)
            ):
                raise ValueError("succeeded batch job result does not match submission")
        elif self.result is not None:
            raise ValueError("only a succeeded batch job may expose a result")
        return self


class BatchRetryRequest(StrictModel):
    rationale: str = Field(min_length=12, max_length=500)


class BatchCancellationRequest(StrictModel):
    rationale: str = Field(min_length=12, max_length=500)


class BatchOrchestrationCommand(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    batch_job_id: str = Field(pattern=rf"^run_{ID}$")
    attempt_id: str = Field(pattern=rf"^tsk_{ID}$")
    attempt_number: int = Field(ge=1, le=MAX_BATCH_ATTEMPTS)
    correlation_id: str = Field(min_length=1, max_length=120)


class OrchestrationSystem(StrEnum):
    INLINE = "inline"
    DAGSTER = "dagster"


class OrchestrationRunState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    UNKNOWN = "unknown"


class BatchOrchestrationHandle(StrictModel):
    system: OrchestrationSystem
    run_id: str = Field(pattern=r"^[A-Za-z0-9._:-]{1,200}$")
    submitted_at: datetime
    executes_inline: bool

    @model_validator(mode="after")
    def validate_handle(self) -> Self:
        if self.submitted_at.tzinfo is None:
            raise ValueError("orchestration timestamp must be timezone-aware")
        if self.executes_inline != (self.system == OrchestrationSystem.INLINE):
            raise ValueError("orchestration execution mode is inconsistent")
        return self


def build_batch_prediction_job(
    submission: BatchPredictionSubmission,
    transitions: list[BatchAttemptTransition],
    result: BatchPredictionManifest | None,
) -> BatchPredictionJob:
    if not transitions:
        raise ValueError("batch job has no attempt evidence")
    grouped: dict[str, list[BatchAttemptTransition]] = {}
    for transition in sorted(
        transitions,
        key=lambda item: (item.attempt_number, item.sequence),
    ):
        if transition.batch_job_id != submission.batch_job_id:
            raise ValueError("batch transition belongs to a different submission")
        if (
            transition.organization_id != submission.organization_id
            or transition.project_id != submission.project_id
        ):
            raise ValueError("batch transition belongs to a different tenant project")
        grouped.setdefault(transition.attempt_id, []).append(transition)
    attempts: list[BatchPredictionAttempt] = []
    for items in grouped.values():
        latest = items[-1]
        run_ids = [
            item.orchestrator_run_id
            for item in items
            if item.orchestrator_run_id is not None
        ]
        attempts.append(
            BatchPredictionAttempt(
                attempt_id=latest.attempt_id,
                attempt_number=latest.attempt_number,
                retry_of_attempt_id=latest.retry_of_attempt_id,
                state=latest.state,
                orchestrator_run_id=run_ids[-1] if run_ids else None,
                failure_code=latest.failure_code,
                transitions=items,
            )
        )
    attempts.sort(key=lambda item: item.attempt_number)
    latest = attempts[-1]
    updated_at = latest.transitions[-1].occurred_at
    return BatchPredictionJob(
        submission=submission,
        state=latest.state,
        attempts=attempts,
        result=result,
        retry_permitted=(
            latest.state in {BatchExecutionState.FAILED, BatchExecutionState.CANCELLED}
            and len(attempts) < submission.max_attempts
        ),
        cancellation_permitted=latest.state
        in {
            BatchExecutionState.SUBMITTED,
            BatchExecutionState.QUEUED,
            BatchExecutionState.RUNNING,
        },
        updated_at=updated_at,
        completed_at=updated_at if latest.state in TERMINAL_BATCH_STATES else None,
    )
