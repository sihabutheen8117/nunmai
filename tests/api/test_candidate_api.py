from fastapi.testclient import TestClient

from nunmai_api.candidate_dependencies import get_candidate_trainer
from nunmai_api.main import app
from tests.api.test_prediction_design_api import create_evidence, design_payload
from tests.api.test_projects import headers
from tests.domain.test_candidate import FakeCandidateTrainer, SlowFakeCandidateTrainer


client = TestClient(app)


def _approved_preparation_and_baseline(tenant: str) -> tuple[str, str]:
    reviewer = "usr_99999999-9999-4999-8999-999999999999"
    project_id, dataset_version_id = create_evidence(tenant)
    design = client.post(
        f"/v1/projects/{project_id}/prediction-designs",
        headers={
            **headers(tenant),
            "Idempotency-Key": "candidate-design-api-0001",
        },
        json=design_payload(dataset_version_id),
    ).json()
    plan_id = design["plan"]["plan_id"]
    approved = client.post(
        f"/v1/projects/{project_id}/prediction-designs/{plan_id}/decisions",
        headers={**headers(tenant), "X-Nunmai-Actor-ID": reviewer},
        json={
            "decision": "approve",
            "actor_roles": ["ml_reviewer"],
            "rationale": "The candidate may use this governed prediction design.",
        },
    )
    assert approved.status_code == 201
    prepared = client.post(
        f"/v1/projects/{project_id}/prediction-designs/{plan_id}/preparations",
        headers={
            **headers(tenant),
            "Idempotency-Key": "candidate-preparation-api-0001",
        },
    )
    assert prepared.status_code == 201
    preparation_run_id = prepared.json()["preparation_run_id"]
    baseline = client.post(
        f"/v1/projects/{project_id}/preparations/{preparation_run_id}/baseline",
        headers={
            **headers(tenant),
            "Idempotency-Key": "candidate-baseline-api-0001",
        },
    )
    assert baseline.status_code == 201
    return project_id, preparation_run_id


def test_candidate_is_retained_nominated_and_sent_for_human_acceptance() -> None:
    tenant = "org_11111111-1111-4111-8111-111111111111"
    project_id, preparation_run_id = _approved_preparation_and_baseline(tenant)
    trainer = FakeCandidateTrainer()
    app.dependency_overrides[get_candidate_trainer] = lambda: trainer
    endpoint = (
        f"/v1/projects/{project_id}/preparations/{preparation_run_id}/candidate"
    )
    request_headers = {
        **headers(tenant, "corr-candidate-api"),
        "Idempotency-Key": "autogluon-candidate-api-0001",
    }

    first = client.post(endpoint, headers=request_headers)
    repeated = client.post(endpoint, headers=request_headers)
    alternate_key = client.post(
        endpoint,
        headers={
            **headers(tenant, "corr-candidate-api"),
            "Idempotency-Key": "autogluon-candidate-api-0002",
        },
    )
    listed = client.get(
        f"/v1/projects/{project_id}/candidate-experiments",
        headers=headers(tenant),
    )

    assert first.status_code == 201, first.text
    assert repeated.status_code == 201
    assert alternate_key.status_code == 201
    assert repeated.json() == first.json()
    assert alternate_key.json() == first.json()
    assert trainer.calls == 1
    manifest = first.json()
    assert manifest["engine"] == "autogluon_tabular"
    assert manifest["recommendation"] == "nominate"
    assert manifest["model_state"] == "candidate"
    assert manifest["selection_used_test_data"] is False
    assert manifest["test_evaluated_once"] is True
    assert manifest["approval_request"]["kind"] == "candidate_acceptance"
    assert listed.status_code == 200
    assert listed.json() == [manifest]
    actions = [
        item["action"]
        for item in client.get("/v1/audit-events", headers=headers(tenant)).json()
    ]
    assert actions.count("model.registered") == 2
    assert actions.count("model.nominated") == 1
    assert actions.count("approval.requested") == 2


def test_missing_autogluon_runtime_is_a_safe_service_failure() -> None:
    tenant = "org_11111111-1111-4111-8111-111111111111"
    project_id, preparation_run_id = _approved_preparation_and_baseline(tenant)

    response = client.post(
        f"/v1/projects/{project_id}/preparations/{preparation_run_id}/candidate",
        headers={
            **headers(tenant),
            "Idempotency-Key": "autogluon-runtime-api-0001",
        },
    )

    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "candidate_training_blocked"
    assert response.json()["detail"]["blockers"] in [
        ["autogluon_unsupported_python"],
        ["autogluon_runtime_unavailable"],
    ]


def _nominated_candidate(tenant: str) -> tuple[str, dict]:
    project_id, preparation_run_id = _approved_preparation_and_baseline(tenant)
    app.dependency_overrides[get_candidate_trainer] = lambda: FakeCandidateTrainer()
    response = client.post(
        f"/v1/projects/{project_id}/preparations/{preparation_run_id}/candidate",
        headers={
            **headers(tenant, "corr-candidate-acceptance-api"),
            "Idempotency-Key": "candidate-acceptance-training-0001",
        },
    )
    assert response.status_code == 201, response.text
    return project_id, response.json()


def test_candidate_acceptance_is_atomic_idempotent_and_tenant_scoped() -> None:
    tenant = "org_11111111-1111-4111-8111-111111111111"
    other_tenant = "org_22222222-2222-4222-8222-222222222222"
    reviewer = "usr_77777777-7777-4777-8777-777777777777"
    project_id, candidate = _nominated_candidate(tenant)
    endpoint = (
        f"/v1/projects/{project_id}/candidate-experiments/"
        f"{candidate['experiment_id']}/acceptance"
    )

    pending = client.get(endpoint, headers=headers(tenant))
    assert pending.status_code == 200
    assert pending.json()["model_state"] == "candidate"
    assert pending.json()["evaluation"]["status"] == "pending"
    assert pending.json()["transition"] is None

    payload = {
        "decision": "approve",
        "actor_roles": ["ml_reviewer"],
        "rationale": "The candidate model card and governed evidence are acceptable.",
    }
    decided = client.post(
        f"{endpoint}/decisions",
        headers={**headers(tenant), "X-Nunmai-Actor-ID": reviewer},
        json=payload,
    )
    repeated = client.post(
        f"{endpoint}/decisions",
        headers={**headers(tenant), "X-Nunmai-Actor-ID": reviewer},
        json=payload,
    )
    fetched = client.get(endpoint, headers=headers(tenant))
    hidden = client.get(endpoint, headers=headers(other_tenant))

    assert decided.status_code == 201, decided.text
    assert repeated.status_code == 201
    assert fetched.status_code == 200
    assert hidden.status_code == 404
    assert decided.json()["model_state"] == "accepted"
    assert decided.json()["evaluation"]["status"] == "approved"
    assert decided.json()["transition"]["to_state"] == "accepted"
    assert repeated.json()["transition"] == decided.json()["transition"]
    assert fetched.json()["transition"] == decided.json()["transition"]
    assert len(fetched.json()["decisions"]) == 1

    conflict = client.post(
        f"{endpoint}/decisions",
        headers={**headers(tenant), "X-Nunmai-Actor-ID": reviewer},
        json={**payload, "decision": "reject"},
    )
    late_reviewer = client.post(
        f"{endpoint}/decisions",
        headers={
            **headers(tenant),
            "X-Nunmai-Actor-ID": "usr_66666666-6666-4666-8666-666666666666",
        },
        json=payload,
    )
    assert conflict.status_code == 409
    assert late_reviewer.status_code == 409

    events = client.get("/v1/audit-events", headers=headers(tenant)).json()
    approval_decided = [item for item in events if item["action"] == "approval.decided"]
    model_accepted = [item for item in events if item["action"] == "model.accepted"]
    assert len(approval_decided) == 2  # prediction design plus candidate acceptance
    assert len(model_accepted) == 1
    candidate_decision_event = next(
        item
        for item in approval_decided
        if item["resource_id"] == candidate["approval_request"]["approval_id"]
    )
    assert model_accepted[0]["previous_event_id"] == candidate_decision_event["id"]


def test_candidate_rejection_and_policy_failures_are_fail_closed() -> None:
    tenant = "org_11111111-1111-4111-8111-111111111111"
    project_id, candidate = _nominated_candidate(tenant)
    endpoint = (
        f"/v1/projects/{project_id}/candidate-experiments/"
        f"{candidate['experiment_id']}/acceptance/decisions"
    )
    unqualified = client.post(
        endpoint,
        headers={
            **headers(tenant),
            "X-Nunmai-Actor-ID": "usr_55555555-5555-4555-8555-555555555555",
        },
        json={
            "decision": "approve",
            "actor_roles": ["data_owner"],
            "rationale": "Attempted approval without the required reviewer role.",
        },
    )
    assert unqualified.status_code == 403

    rejected = client.post(
        endpoint,
        headers={
            **headers(tenant),
            "X-Nunmai-Actor-ID": "usr_44444444-4444-4444-8444-444444444444",
        },
        json={
            "decision": "reject",
            "actor_roles": ["ml_reviewer"],
            "rationale": "The retained candidate evidence is insufficient for acceptance.",
        },
    )
    assert rejected.status_code == 201, rejected.text
    assert rejected.json()["model_state"] == "rejected"
    assert rejected.json()["evaluation"]["status"] == "rejected"
    assert rejected.json()["transition"]["action"] == "reject"


def test_no_go_experiment_cannot_enter_candidate_acceptance() -> None:
    tenant = "org_11111111-1111-4111-8111-111111111111"
    project_id, preparation_run_id = _approved_preparation_and_baseline(tenant)
    app.dependency_overrides[get_candidate_trainer] = lambda: SlowFakeCandidateTrainer()
    response = client.post(
        f"/v1/projects/{project_id}/preparations/{preparation_run_id}/candidate",
        headers={
            **headers(tenant),
            "Idempotency-Key": "candidate-no-go-acceptance-0001",
        },
    )
    assert response.status_code == 201
    candidate = response.json()
    assert candidate["recommendation"] == "no_go"
    review = client.get(
        f"/v1/projects/{project_id}/candidate-experiments/"
        f"{candidate['experiment_id']}/acceptance",
        headers=headers(tenant),
    )
    assert review.status_code == 409
