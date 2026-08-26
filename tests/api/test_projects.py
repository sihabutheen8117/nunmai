from fastapi.testclient import TestClient

from nunmai_api.main import app

client = TestClient(app)


def headers(tenant: str, correlation: str = "test-request") -> dict[str, str]:
    return {
        "X-Nunmai-Tenant-ID": tenant,
        "X-Nunmai-Actor-ID": "usr_88888888-8888-4888-8888-888888888888",
        "X-Correlation-ID": correlation,
    }


def test_health_does_not_require_tenant_context() -> None:
    response = client.get("/health/live")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_project_creation_emits_tenant_scoped_audit_event() -> None:
    tenant = "org_22222222-2222-4222-8222-222222222222"
    response = client.post(
        "/v1/projects",
        headers=headers(tenant, "corr-create-project"),
        json={
            "name": "Customer churn",
            "description": "Golden vertical slice",
            "prediction_goal": "Predict churn 30 days before renewal",
        },
    )

    assert response.status_code == 201
    project = response.json()
    assert project["organization_id"] == tenant
    assert project["status"] == "draft"

    events = client.get("/v1/audit-events", headers=headers(tenant)).json()
    assert len(events) == 1
    assert events[0]["action"] == "project.created"
    assert events[0]["resource_id"] == project["id"]
    assert events[0]["correlation_id"] == "corr-create-project"


def test_projects_are_isolated_by_tenant() -> None:
    first = "org_11111111-1111-4111-8111-111111111111"
    second = "org_22222222-2222-4222-8222-222222222222"
    payload = {"name": "Shared display name"}

    assert client.post("/v1/projects", headers=headers(first), json=payload).status_code == 201
    assert client.post("/v1/projects", headers=headers(second), json=payload).status_code == 201

    first_projects = client.get("/v1/projects", headers=headers(first)).json()
    second_projects = client.get("/v1/projects", headers=headers(second)).json()

    assert len(first_projects) == 1
    assert len(second_projects) == 1
    assert first_projects[0]["organization_id"] == first
    assert second_projects[0]["organization_id"] == second


def test_duplicate_project_name_within_tenant_is_rejected() -> None:
    tenant = "org_22222222-2222-4222-8222-222222222222"
    payload = {"name": "Customer churn"}

    assert client.post("/v1/projects", headers=headers(tenant), json=payload).status_code == 201
    duplicate = client.post("/v1/projects", headers=headers(tenant), json=payload)

    assert duplicate.status_code == 409


def test_project_request_cannot_select_tenant_from_body() -> None:
    response = client.post(
        "/v1/projects",
        headers=headers("org_22222222-2222-4222-8222-222222222222"),
        json={
            "name": "Unsafe request",
            "organization_id": "org_99999999-9999-4999-8999-999999999999"
        },
    )

    assert response.status_code == 422
