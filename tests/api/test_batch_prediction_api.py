from io import BytesIO

import pyarrow.parquet as pq
from fastapi.testclient import TestClient

from nunmai_api.batch_prediction_dependencies import get_batch_prediction_runtime
from nunmai_api.main import app
from nunmai_api.packaging_dependencies import get_model_packager
from tests.api.test_model_package_api import _accept_candidate
from tests.api.test_projects import headers
from tests.domain.test_batch_prediction import FakeBatchPredictionRuntime, batch_csv
from tests.domain.test_model_package import FakeModelPackager


client = TestClient(app)


def _validated_package(tenant: str) -> tuple[str, dict]:
    project_id, candidate = _accept_candidate(tenant)
    app.dependency_overrides[get_model_packager] = lambda: FakeModelPackager()
    response = client.post(
        f"/v1/projects/{project_id}/candidate-experiments/"
        f"{candidate['experiment_id']}/package",
        headers={
            **headers(tenant, "corr-batch-package"),
            "Idempotency-Key": "batch-package-api-0001",
        },
    )
    assert response.status_code == 201, response.text
    return project_id, response.json()


def test_batch_prediction_api_is_idempotent_downloadable_and_tenant_scoped() -> None:
    tenant = "org_11111111-1111-4111-8111-111111111111"
    other_tenant = "org_22222222-2222-4222-8222-222222222222"
    project_id, package = _validated_package(tenant)
    runtime = FakeBatchPredictionRuntime()
    app.dependency_overrides[get_batch_prediction_runtime] = lambda: runtime
    body = batch_csv(package["serving_input_columns"])
    endpoint = (
        f"/v1/projects/{project_id}/model-packages/{package['deployment_id']}"
        "/batch-predictions"
    )
    request_headers = {
        **headers(tenant, "corr-batch-api"),
        "Idempotency-Key": "batch-prediction-api-0001",
        "Content-Type": "text/csv",
    }
    params = {
        "entity_key_column": "customer_ref",
        "event_time_column": "event_time",
    }

    first = client.post(endpoint, headers=request_headers, params=params, content=body)
    repeated = client.post(endpoint, headers=request_headers, params=params, content=body)
    assert first.status_code == 201, first.text
    assert repeated.status_code == 201
    assert repeated.json() == first.json()
    assert runtime.calls == 1
    manifest = first.json()

    listed = client.get(
        f"/v1/projects/{project_id}/batch-predictions",
        headers=headers(tenant),
    )
    fetched = client.get(
        f"/v1/projects/{project_id}/batch-predictions/{manifest['batch_job_id']}",
        headers=headers(tenant),
    )
    downloaded = client.get(
        f"/v1/projects/{project_id}/batch-predictions/"
        f"{manifest['batch_job_id']}/download",
        headers=headers(tenant),
    )
    hidden = client.get(
        f"/v1/projects/{project_id}/batch-predictions/{manifest['batch_job_id']}",
        headers=headers(other_tenant),
    )
    assert listed.status_code == 200
    assert listed.json() == [manifest]
    assert fetched.json() == manifest
    assert hidden.status_code == 404
    assert downloaded.status_code == 200
    assert downloaded.headers["content-type"] == "application/vnd.apache.parquet"
    output = pq.read_table(BytesIO(downloaded.content))
    assert output.num_rows == 2
    assert output.column("entity_key").to_pylist() == [
        "customer-001",
        "customer-002",
    ]

    conflict = client.post(
        endpoint,
        headers=request_headers,
        params=params,
        content=body + b"\n",
    )
    assert conflict.status_code == 422
    assert "batch_prediction_retry_mismatch" in conflict.text

    events = client.get("/v1/audit-events", headers=headers(tenant)).json()
    completed = [
        item for item in events if item["action"] == "prediction.batch_completed"
    ]
    packaged = [item for item in events if item["action"] == "deployment.packaged"]
    assert len(completed) == 1
    assert completed[0]["previous_event_id"] == packaged[0]["id"]


def test_unvalidated_or_signature_mismatched_batch_is_blocked() -> None:
    tenant = "org_11111111-1111-4111-8111-111111111111"
    project_id, package = _validated_package(tenant)
    runtime = FakeBatchPredictionRuntime()
    app.dependency_overrides[get_batch_prediction_runtime] = lambda: runtime

    response = client.post(
        f"/v1/projects/{project_id}/model-packages/{package['deployment_id']}"
        "/batch-predictions",
        headers={
            **headers(tenant),
            "Idempotency-Key": "batch-prediction-api-0002",
            "Content-Type": "text/csv",
        },
        params={"entity_key_column": "customer_ref"},
        content=b"customer_ref,unexpected\ncustomer-1,1\n",
    )
    assert response.status_code == 422
    assert "batch_csv_signature_mismatch" in response.text
    assert runtime.calls == 0

    missing = client.post(
        f"/v1/projects/{project_id}/model-packages/"
        "dep_99999999-9999-4999-8999-999999999999/batch-predictions",
        headers={
            **headers(tenant),
            "Idempotency-Key": "batch-prediction-api-0003",
            "Content-Type": "text/csv",
        },
        params={"entity_key_column": "customer_ref"},
        content=b"customer_ref,x\ncustomer-1,1\n",
    )
    assert missing.status_code == 404
