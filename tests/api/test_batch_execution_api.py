from datetime import UTC, datetime

from fastapi.testclient import TestClient

from nunmai_adapters.batch_prediction import BatchPredictionRuntimeError
from nunmai_adapters.orchestration import OrchestrationError
from nunmai_api.batch_prediction_dependencies import get_batch_prediction_runtime
from nunmai_api.main import app
from nunmai_api.orchestration_dependencies import get_batch_orchestrator
from nunmai_contracts.batch_execution import (
    BatchOrchestrationHandle,
    OrchestrationRunState,
    OrchestrationSystem,
)
from tests.api.test_batch_prediction_api import _validated_package
from tests.api.test_projects import headers
from tests.domain.test_batch_prediction import FakeBatchPredictionRuntime, batch_csv


client = TestClient(app)


class FailingRuntime(FakeBatchPredictionRuntime):
    def predict(self, *, package, package_bundle, rows):
        self.calls += 1
        raise BatchPredictionRuntimeError("bentoml_batch_fixture_failure")


class DeferredOrchestrator:
    def __init__(self) -> None:
        self.status = OrchestrationRunState.QUEUED
        self.cancelled: list[str] = []

    def submit(self, command):
        return BatchOrchestrationHandle(
            system=OrchestrationSystem.DAGSTER,
            run_id=f"dagster:{command.attempt_id}",
            submitted_at=datetime.now(UTC),
            executes_inline=False,
        )

    def get_status(self, run_id):
        return self.status

    def cancel(self, run_id):
        self.cancelled.append(run_id)


def _submit(tenant: str, project_id: str, package: dict, body: bytes, key: str):
    return client.post(
        f"/v1/projects/{project_id}/model-packages/{package['deployment_id']}/batch-jobs",
        headers={
            **headers(tenant, "corr-durable-batch"),
            "Idempotency-Key": key,
            "Content-Type": "text/csv",
        },
        params={
            "entity_key_column": "customer_ref",
            "event_time_column": "event_time",
        },
        content=body,
    )


def test_inline_durable_batch_is_idempotent_and_retains_every_transition() -> None:
    tenant = "org_11111111-1111-4111-8111-111111111111"
    project_id, package = _validated_package(tenant)
    runtime = FakeBatchPredictionRuntime()
    app.dependency_overrides[get_batch_prediction_runtime] = lambda: runtime
    body = batch_csv(package["serving_input_columns"])

    first = _submit(tenant, project_id, package, body, "durable-batch-api-0001")
    repeated = _submit(tenant, project_id, package, body, "durable-batch-api-0001")

    assert first.status_code == 201, first.text
    assert repeated.status_code == 201
    assert repeated.json() == first.json()
    assert runtime.calls == 1
    job = first.json()
    assert job["state"] == "succeeded"
    assert job["result"]["progress"]["attempt_count"] == 1
    assert [item["state"] for item in job["attempts"][0]["transitions"]] == [
        "submitted",
        "queued",
        "running",
        "succeeded",
    ]
    listed = client.get(
        f"/v1/projects/{project_id}/batch-jobs",
        headers=headers(tenant),
    )
    assert listed.json() == [job]

    denied = client.post(
        f"/v1/projects/{project_id}/batch-jobs/{job['submission']['batch_job_id']}/retry",
        headers=headers(tenant, "corr-denied-retry"),
        json={"rationale": "Retry should not be allowed after success."},
    )
    assert denied.status_code == 409
    events = client.get("/v1/audit-events", headers=headers(tenant)).json()
    assert any(
        item["action"] == "prediction.batch_retry_requested"
        and item["outcome"] == "denied"
        and item["reason_code"] == "batch_retry_not_permitted"
        for item in events
    )


def test_failed_batch_retries_same_input_as_a_new_attempt() -> None:
    tenant = "org_11111111-1111-4111-8111-111111111111"
    project_id, package = _validated_package(tenant)
    failing = FailingRuntime()
    app.dependency_overrides[get_batch_prediction_runtime] = lambda: failing
    body = batch_csv(package["serving_input_columns"])

    failed = _submit(tenant, project_id, package, body, "durable-batch-api-0002")
    assert failed.status_code == 201, failed.text
    failed_job = failed.json()
    assert failed_job["state"] == "failed"
    assert failed_job["retry_permitted"] is True
    assert failed_job["attempts"][0]["failure_code"] == "bentoml_batch_fixture_failure"

    succeeding = FakeBatchPredictionRuntime()
    app.dependency_overrides[get_batch_prediction_runtime] = lambda: succeeding
    retried = client.post(
        f"/v1/projects/{project_id}/batch-jobs/"
        f"{failed_job['submission']['batch_job_id']}/retry",
        headers=headers(tenant, "corr-durable-retry"),
        json={"rationale": "The isolated runtime dependency has recovered."},
    )
    assert retried.status_code == 200, retried.text
    job = retried.json()
    assert job["state"] == "succeeded"
    assert len(job["attempts"]) == 2
    assert job["attempts"][1]["retry_of_attempt_id"] == job["attempts"][0]["attempt_id"]
    assert job["result"]["progress"]["attempt_count"] == 2
    assert job["result"]["input_artifact"] == job["submission"]["input_artifact"]


def test_deferred_cancellation_is_durable_and_reconciled_from_dagster() -> None:
    tenant = "org_11111111-1111-4111-8111-111111111111"
    project_id, package = _validated_package(tenant)
    orchestrator = DeferredOrchestrator()
    app.dependency_overrides[get_batch_orchestrator] = lambda: orchestrator
    app.dependency_overrides[get_batch_prediction_runtime] = (
        lambda: FakeBatchPredictionRuntime()
    )
    body = batch_csv(package["serving_input_columns"])
    submitted = _submit(
        tenant,
        project_id,
        package,
        body,
        "durable-batch-api-0003",
    )
    assert submitted.status_code == 201
    job = submitted.json()
    assert job["state"] == "queued"
    batch_job_id = job["submission"]["batch_job_id"]

    cancelled = client.post(
        f"/v1/projects/{project_id}/batch-jobs/{batch_job_id}/cancel",
        headers=headers(tenant, "corr-durable-cancel"),
        json={"rationale": "The operator selected the wrong scoring cohort."},
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["state"] == "cancellation_requested"
    assert orchestrator.cancelled == [job["attempts"][0]["orchestrator_run_id"]]

    orchestrator.status = OrchestrationRunState.CANCELLED
    reconciled = client.post(
        f"/v1/projects/{project_id}/batch-jobs/{batch_job_id}/reconcile",
        headers=headers(tenant, "corr-durable-reconcile"),
    )
    assert reconciled.status_code == 200
    assert reconciled.json()["state"] == "cancelled"
    assert reconciled.json()["retry_permitted"] is True
