from pathlib import Path

from fastapi.testclient import TestClient

from nunmai_api.main import app

from tests.api.test_projects import headers


client = TestClient(app)


def create_project(tenant: str) -> str:
    response = client.post(
        "/v1/projects",
        headers=headers(tenant),
        json={"name": "CSV prediction project"},
    )
    assert response.status_code == 201
    return response.json()["id"]


def csv_headers(tenant: str, key: str = "csv-api-snapshot-0001") -> dict[str, str]:
    return {
        **headers(tenant, "corr-api-csv"),
        "Content-Type": "text/csv",
        "X-Nunmai-File-Name": "customers.csv",
        "Idempotency-Key": key,
    }


def test_csv_snapshot_profile_endpoint_is_tenant_scoped_audited_and_idempotent() -> None:
    tenant = "org_11111111-1111-4111-8111-111111111111"
    project_id = create_project(tenant)
    csv = b"customer_id,spend,churned\nA,10.5,false\nB,20.0,true\n"
    endpoint = f"/v1/projects/{project_id}/csv-snapshots"

    first = client.post(endpoint, headers=csv_headers(tenant), content=csv)
    second = client.post(endpoint, headers=csv_headers(tenant), content=csv)

    assert first.status_code == 201
    assert second.status_code == 201
    assert second.json() == first.json()
    result = first.json()
    assert result["snapshot"]["total_row_count"] == 2
    assert result["snapshot"]["assets"][0]["artifacts"][0]["media_type"] == (
        "application/vnd.apache.parquet"
    )
    assert result["profile"]["column_count"] == 3

    listed = client.get(
        f"/v1/projects/{project_id}/snapshot-profiles",
        headers=headers(tenant),
    )
    assert listed.status_code == 200
    assert listed.json() == [result]

    events = client.get("/v1/audit-events", headers=headers(tenant)).json()
    snapshot_events = [item for item in events if item["action"] == "snapshot.published"]
    assert len(snapshot_events) == 1
    assert snapshot_events[0]["resource_id"] == result["snapshot"]["dataset_version_id"]
    assert snapshot_events[0]["resource_evidence_sha256"]


def test_csv_snapshot_rejects_cross_tenant_project_and_idempotency_reuse() -> None:
    first_tenant = "org_11111111-1111-4111-8111-111111111111"
    second_tenant = "org_22222222-2222-4222-8222-222222222222"
    project_id = create_project(first_tenant)
    endpoint = f"/v1/projects/{project_id}/csv-snapshots"

    hidden = client.post(
        endpoint,
        headers=csv_headers(second_tenant),
        content=b"id,target\n1,true\n",
    )
    assert hidden.status_code == 404

    first = client.post(
        endpoint,
        headers=csv_headers(first_tenant),
        content=b"id,target\n1,true\n",
    )
    conflict = client.post(
        endpoint,
        headers=csv_headers(first_tenant),
        content=b"id,target\n2,false\n",
    )
    assert first.status_code == 201
    assert conflict.status_code == 409
