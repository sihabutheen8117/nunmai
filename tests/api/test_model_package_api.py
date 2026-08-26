from fastapi.testclient import TestClient

from nunmai_api.main import app
from nunmai_api.packaging_dependencies import get_model_packager
from tests.api.test_candidate_api import _nominated_candidate
from tests.api.test_projects import headers
from tests.domain.test_model_package import FakeModelPackager


client = TestClient(app)


def _accept_candidate(tenant: str) -> tuple[str, dict]:
    project_id, candidate = _nominated_candidate(tenant)
    response = client.post(
        f"/v1/projects/{project_id}/candidate-experiments/"
        f"{candidate['experiment_id']}/acceptance/decisions",
        headers={
            **headers(tenant, "corr-package-acceptance"),
            "X-Nunmai-Actor-ID": "usr_77777777-7777-4777-8777-777777777777",
        },
        json={
            "decision": "approve",
            "actor_roles": ["ml_reviewer"],
            "rationale": "The immutable candidate evidence is accepted for packaging validation.",
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["model_state"] == "accepted"
    return project_id, candidate


def test_accepted_candidate_package_is_idempotent_traceable_and_tenant_scoped() -> None:
    tenant = "org_11111111-1111-4111-8111-111111111111"
    other_tenant = "org_22222222-2222-4222-8222-222222222222"
    project_id, candidate = _accept_candidate(tenant)
    packager = FakeModelPackager()
    app.dependency_overrides[get_model_packager] = lambda: packager
    endpoint = (
        f"/v1/projects/{project_id}/candidate-experiments/"
        f"{candidate['experiment_id']}/package"
    )
    request_headers = {
        **headers(tenant, "corr-model-package-api"),
        "Idempotency-Key": "bentoml-package-api-0001",
    }

    first = client.post(endpoint, headers=request_headers)
    repeated = client.post(endpoint, headers=request_headers)
    alternate_key = client.post(
        endpoint,
        headers={
            **headers(tenant, "corr-model-package-api"),
            "Idempotency-Key": "bentoml-package-api-0002",
        },
    )
    listed = client.get(
        f"/v1/projects/{project_id}/model-packages",
        headers=headers(tenant),
    )
    hidden = client.get(
        f"/v1/projects/{project_id}/model-packages",
        headers=headers(other_tenant),
    )

    assert first.status_code == 201, first.text
    assert repeated.status_code == 201
    assert alternate_key.status_code == 201
    assert repeated.json() == first.json()
    assert alternate_key.json() == first.json()
    assert packager.calls == 1
    manifest = first.json()
    assert manifest["state"] == "package_validated"
    assert manifest["production_traffic_authorized"] is False
    assert manifest["parity"]["passed"] is True
    assert manifest["acceptance_transition"]["to_state"] == "accepted"
    assert listed.status_code == 200
    assert listed.json() == [manifest]
    assert hidden.status_code == 404
    events = client.get("/v1/audit-events", headers=headers(tenant)).json()
    packaged = [item for item in events if item["action"] == "deployment.packaged"]
    accepted = [item for item in events if item["action"] == "model.accepted"]
    assert len(packaged) == 1
    assert packaged[0]["previous_event_id"] == accepted[0]["id"]


def test_unaccepted_candidate_cannot_enter_packaging() -> None:
    tenant = "org_11111111-1111-4111-8111-111111111111"
    project_id, candidate = _nominated_candidate(tenant)
    packager = FakeModelPackager()
    app.dependency_overrides[get_model_packager] = lambda: packager

    response = client.post(
        f"/v1/projects/{project_id}/candidate-experiments/"
        f"{candidate['experiment_id']}/package",
        headers={
            **headers(tenant),
            "Idempotency-Key": "unaccepted-package-api-0001",
        },
    )

    assert response.status_code == 409
    assert packager.calls == 0
