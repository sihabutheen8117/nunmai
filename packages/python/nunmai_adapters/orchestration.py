"""Orchestration boundary with inline development and Dagster GraphQL adapters."""

from collections.abc import Callable
from datetime import UTC, datetime
import json
from typing import Protocol, runtime_checkable
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, urlopen

from nunmai_contracts.batch_execution import (
    BatchOrchestrationCommand,
    BatchOrchestrationHandle,
    OrchestrationRunState,
    OrchestrationSystem,
)


class OrchestrationError(RuntimeError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@runtime_checkable
class BatchOrchestrator(Protocol):
    def submit(self, command: BatchOrchestrationCommand) -> BatchOrchestrationHandle: ...

    def get_status(self, run_id: str) -> OrchestrationRunState: ...

    def cancel(self, run_id: str) -> None: ...


def _utc_now() -> datetime:
    return datetime.now(UTC)


class InlineBatchOrchestrator(BatchOrchestrator):
    """Zero-setup adapter; the coordinator executes the attempt after submission."""

    def __init__(self, *, clock: Callable[[], datetime] = _utc_now) -> None:
        self.clock = clock

    def submit(self, command: BatchOrchestrationCommand) -> BatchOrchestrationHandle:
        return BatchOrchestrationHandle(
            system=OrchestrationSystem.INLINE,
            run_id=f"inline:{command.attempt_id}",
            submitted_at=self.clock(),
            executes_inline=True,
        )

    def get_status(self, run_id: str) -> OrchestrationRunState:
        if not run_id.startswith("inline:tsk_"):
            raise OrchestrationError("orchestration_run_not_found")
        return OrchestrationRunState.QUEUED

    def cancel(self, run_id: str) -> None:
        if not run_id.startswith("inline:tsk_"):
            raise OrchestrationError("orchestration_run_not_found")


GraphQLTransport = Callable[[str, bytes, float], dict[str, object]]


def _urllib_graphql_transport(
    endpoint: str,
    content: bytes,
    timeout_seconds: float,
) -> dict[str, object]:
    request = Request(
        endpoint,
        data=content,
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "nunmai-control-plane/dagster-adapter-v1",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout_seconds) as response:  # noqa: S310
            payload = response.read()
    except (HTTPError, URLError, OSError) as exc:
        raise OrchestrationError("dagster_unavailable") from exc
    try:
        decoded = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OrchestrationError("dagster_response_invalid") from exc
    if not isinstance(decoded, dict):
        raise OrchestrationError("dagster_response_invalid")
    return decoded


_SUBMIT_MUTATION = """
mutation NunmaiSubmitBatch($executionParams: ExecutionParams!) {
  launchPipelineExecution(executionParams: $executionParams) {
    __typename
    ... on LaunchPipelineRunSuccess { run { runId } }
    ... on InvalidStepError { invalidStepKey }
    ... on InvalidOutputError { stepKey invalidOutputName }
    ... on ConflictingExecutionParamsError { message }
    ... on PresetNotFoundError { message }
    ... on PipelineRunConflict { message }
    ... on PipelineConfigValidationInvalid { errors { message path reason } }
    ... on PipelineNotFoundError { message }
    ... on PythonError { message }
    ... on UnauthorizedError { message }
  }
}
"""

_STATUS_QUERY = """
query NunmaiBatchStatus($runId: ID!) {
  pipelineRunOrError(runId: $runId) {
    __typename
    ... on PipelineRun { status }
    ... on PipelineRunNotFoundError { message }
    ... on PythonError { message }
  }
}
"""

_CANCEL_MUTATION = """
mutation NunmaiCancelBatch($runId: String!) {
  terminateRun(runId: $runId) {
    __typename
    ... on TerminateRunSuccess { run { runId } }
    ... on TerminateRunFailure { message }
    ... on RunNotFoundError { runId }
    ... on PythonError { message }
    ... on UnauthorizedError { message }
  }
}
"""


class DagsterGraphQLBatchOrchestrator(BatchOrchestrator):
    """Submit and cancel the pinned batch job through Dagster's GraphQL API."""

    def __init__(
        self,
        endpoint: str,
        *,
        repository_location_name: str = "nunmai_batch_worker",
        repository_name: str = "__repository__",
        job_name: str = "nunmai_batch_prediction",
        timeout_seconds: float = 10.0,
        transport: GraphQLTransport = _urllib_graphql_transport,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        parsed = urlsplit(endpoint)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Dagster GraphQL endpoint is invalid")
        path = parsed.path.rstrip("/")
        if not path.endswith("/graphql"):
            path += "/graphql"
        self.endpoint = urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))
        self.repository_location_name = repository_location_name
        self.repository_name = repository_name
        self.job_name = job_name
        self.timeout_seconds = timeout_seconds
        self.transport = transport
        self.clock = clock

    def _execute(self, query: str, variables: dict[str, object]) -> dict[str, object]:
        payload = json.dumps(
            {"query": query, "variables": variables},
            separators=(",", ":"),
        ).encode("utf-8")
        response = self.transport(self.endpoint, payload, self.timeout_seconds)
        if response.get("errors"):
            raise OrchestrationError("dagster_graphql_error")
        data = response.get("data")
        if not isinstance(data, dict):
            raise OrchestrationError("dagster_response_invalid")
        return data

    def submit(self, command: BatchOrchestrationCommand) -> BatchOrchestrationHandle:
        config = command.model_dump(mode="json")
        variables: dict[str, object] = {
            "executionParams": {
                "selector": {
                    "repositoryLocationName": self.repository_location_name,
                    "repositoryName": self.repository_name,
                    "pipelineName": self.job_name,
                    "solidSelection": None,
                    "assetSelection": None,
                },
                "runConfigData": {
                    "ops": {"execute_batch_prediction": {"config": config}}
                },
                "mode": "default",
                "executionMetadata": {
                    "tags": [
                        {"key": "nunmai/batch_job_id", "value": command.batch_job_id},
                        {"key": "nunmai/attempt_id", "value": command.attempt_id},
                        {"key": "nunmai/organization_id", "value": command.organization_id},
                    ]
                },
            }
        }
        result = self._execute(_SUBMIT_MUTATION, variables).get(
            "launchPipelineExecution"
        )
        if not isinstance(result, dict):
            raise OrchestrationError("dagster_response_invalid")
        if result.get("__typename") not in {
            "LaunchPipelineRunSuccess",
            "LaunchRunSuccess",
        }:
            raise OrchestrationError("dagster_submission_rejected")
        run = result.get("run")
        run_id = run.get("runId") if isinstance(run, dict) else None
        if not isinstance(run_id, str) or not run_id:
            raise OrchestrationError("dagster_response_invalid")
        return BatchOrchestrationHandle(
            system=OrchestrationSystem.DAGSTER,
            run_id=run_id,
            submitted_at=self.clock(),
            executes_inline=False,
        )

    def get_status(self, run_id: str) -> OrchestrationRunState:
        result = self._execute(_STATUS_QUERY, {"runId": run_id}).get(
            "pipelineRunOrError"
        )
        if not isinstance(result, dict) or result.get("__typename") not in {
            "PipelineRun",
            "Run",
        }:
            raise OrchestrationError("dagster_run_not_found")
        status = result.get("status")
        mappings = {
            "QUEUED": OrchestrationRunState.QUEUED,
            "NOT_STARTED": OrchestrationRunState.QUEUED,
            "STARTING": OrchestrationRunState.RUNNING,
            "STARTED": OrchestrationRunState.RUNNING,
            "CANCELING": OrchestrationRunState.RUNNING,
            "SUCCESS": OrchestrationRunState.SUCCEEDED,
            "FAILURE": OrchestrationRunState.FAILED,
            "CANCELED": OrchestrationRunState.CANCELLED,
        }
        return mappings.get(str(status), OrchestrationRunState.UNKNOWN)

    def cancel(self, run_id: str) -> None:
        result = self._execute(_CANCEL_MUTATION, {"runId": run_id}).get(
            "terminateRun"
        )
        if not isinstance(result, dict):
            raise OrchestrationError("dagster_response_invalid")
        if result.get("__typename") != "TerminateRunSuccess":
            raise OrchestrationError("dagster_cancellation_rejected")
