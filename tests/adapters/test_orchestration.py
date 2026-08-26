from datetime import UTC, datetime
import json

import pytest

from nunmai_adapters.orchestration import (
    DagsterGraphQLBatchOrchestrator,
    OrchestrationError,
)
from nunmai_contracts.batch_execution import (
    BatchOrchestrationCommand,
    OrchestrationRunState,
)


def command() -> BatchOrchestrationCommand:
    return BatchOrchestrationCommand(
        organization_id="org_11111111-1111-4111-8111-111111111111",
        project_id="prj_22222222-2222-4222-8222-222222222222",
        batch_job_id="run_33333333-3333-4333-8333-333333333333",
        attempt_id="tsk_44444444-4444-4444-8444-444444444444",
        attempt_number=1,
        correlation_id="corr-dagster-test",
    )


def test_dagster_adapter_submits_status_checks_and_cancels_without_dependency() -> None:
    requests: list[dict] = []

    def transport(endpoint, content, timeout):
        assert endpoint == "http://orchestrator-web:3000/graphql"
        assert timeout == 10.0
        payload = json.loads(content)
        requests.append(payload)
        query = payload["query"]
        if "NunmaiSubmitBatch" in query:
            return {
                "data": {
                    "launchPipelineExecution": {
                        "__typename": "LaunchPipelineRunSuccess",
                        "run": {"runId": "dagster-run-123"},
                    }
                }
            }
        if "NunmaiBatchStatus" in query:
            return {
                "data": {
                    "pipelineRunOrError": {
                        "__typename": "PipelineRun",
                        "status": "STARTED",
                    }
                }
            }
        return {
            "data": {
                "terminateRun": {
                    "__typename": "TerminateRunSuccess",
                    "run": {"runId": "dagster-run-123"},
                }
            }
        }

    adapter = DagsterGraphQLBatchOrchestrator(
        "http://orchestrator-web:3000",
        transport=transport,
        clock=lambda: datetime(2026, 8, 25, 10, 30, tzinfo=UTC),
    )
    handle = adapter.submit(command())
    assert handle.run_id == "dagster-run-123"
    assert handle.executes_inline is False
    assert adapter.get_status(handle.run_id) == OrchestrationRunState.RUNNING
    adapter.cancel(handle.run_id)

    config = requests[0]["variables"]["executionParams"]
    assert config["selector"]["repositoryName"] == "__repository__"
    assert config["selector"]["pipelineName"] == "nunmai_batch_prediction"
    assert (
        config["runConfigData"]["ops"]["execute_batch_prediction"]["config"]
        == command().model_dump(mode="json")
    )


def test_dagster_adapter_reduces_native_errors_to_safe_codes() -> None:
    adapter = DagsterGraphQLBatchOrchestrator(
        "https://dagster.example.test/graphql",
        transport=lambda *_: {
            "data": {
                "launchPipelineExecution": {
                    "__typename": "UnauthorizedError",
                    "message": "sensitive native detail",
                }
            }
        },
    )
    with pytest.raises(OrchestrationError, match="dagster_submission_rejected"):
        adapter.submit(command())
