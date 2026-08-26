from fastapi.testclient import TestClient

from nunmai_adapters.tracking import ExperimentTrackingError
from nunmai_api.main import app
from nunmai_api.tracking_dependencies import get_experiment_tracker
from nunmai_contracts.baseline import (
    BaselineExperimentManifest,
    ExperimentTrackingBackend,
)
from tests.api.test_projects import headers


client = TestClient(app)


def create_evidence(tenant: str) -> tuple[str, str]:
    project = client.post(
        "/v1/projects",
        headers=headers(tenant),
        json={"name": "Governed design project"},
    ).json()
    rows = [
        "customer_id,amount,segment,constant,churned,status_after_30d"
    ] + [
        f"C{index:03d},{10 + index / 2},{'smb' if index % 2 else 'enterprise'},"
        f"same,{'true' if index % 3 == 0 else 'false'},"
        f"{'cancelled' if index % 3 == 0 else 'active'}"
        for index in range(30)
    ]
    snapshot = client.post(
        f"/v1/projects/{project['id']}/csv-snapshots",
        headers={
            **headers(tenant),
            "Content-Type": "text/csv",
            "X-Nunmai-File-Name": "design.csv",
            "Idempotency-Key": "design-api-evidence-0001",
        },
        content=("\n".join(rows) + "\n").encode(),
    )
    assert snapshot.status_code == 201
    return project["id"], snapshot.json()["snapshot"]["dataset_version_id"]


def design_payload(dataset_version_id: str) -> dict[str, object]:
    return {
        "dataset_version_id": dataset_version_id,
        "target": "churned",
        "positive_class": True,
        "entity_keys": ["customer_id"],
        "column_availability": [
            {"column_name": "amount", "availability": "at_prediction"},
            {"column_name": "segment", "availability": "at_prediction"},
            {"column_name": "constant", "availability": "at_prediction"},
        ],
        "primary_metric": "roc_auc",
    }


def test_prediction_design_is_approval_gated_audited_and_idempotent() -> None:
    tenant = "org_11111111-1111-4111-8111-111111111111"
    project_id, dataset_version_id = create_evidence(tenant)
    endpoint = f"/v1/projects/{project_id}/prediction-designs"
    request_headers = {
        **headers(tenant, "corr-design-api"),
        "Idempotency-Key": "prediction-design-api-0001",
    }

    first = client.post(
        endpoint,
        headers=request_headers,
        json=design_payload(dataset_version_id),
    )
    second = client.post(
        endpoint,
        headers=request_headers,
        json=design_payload(dataset_version_id),
    )

    assert first.status_code == 201
    assert second.status_code == 201
    assert second.json() == first.json()
    proposal = first.json()
    assert proposal["plan"]["objective"]["task_type"] == "binary_classification"
    assert {item["name"] for item in proposal["plan"]["features"]} == {
        "amount",
        "segment",
    }
    assert proposal["approval_request"]["kind"] == "prediction_design"
    assert proposal["approval_request"]["policy"]["allow_requester_decision"] is False

    listed = client.get(endpoint, headers=headers(tenant))
    assert listed.status_code == 200
    assert listed.json() == [proposal]

    events = client.get("/v1/audit-events", headers=headers(tenant)).json()
    assert sum(item["action"] == "plan.validated" for item in events) == 1
    assert sum(item["action"] == "approval.requested" for item in events) == 1

    changed = design_payload(dataset_version_id)
    changed["primary_metric"] = "pr_auc"
    conflict = client.post(endpoint, headers=request_headers, json=changed)
    assert conflict.status_code == 409


def test_prediction_design_fails_closed_on_unknown_availability_and_cross_tenant() -> None:
    tenant = "org_11111111-1111-4111-8111-111111111111"
    other = "org_22222222-2222-4222-8222-222222222222"
    project_id, dataset_version_id = create_evidence(tenant)
    endpoint = f"/v1/projects/{project_id}/prediction-designs"
    payload = design_payload(dataset_version_id)
    payload["column_availability"][0]["availability"] = "unknown"

    blocked = client.post(
        endpoint,
        headers={
            **headers(tenant),
            "Idempotency-Key": "prediction-design-api-0002",
        },
        json=payload,
    )
    hidden = client.post(
        endpoint,
        headers={
            **headers(other),
            "Idempotency-Key": "prediction-design-api-0003",
        },
        json=design_payload(dataset_version_id),
    )

    assert blocked.status_code == 422
    assert "availability_confirmation_required:amount" in blocked.json()["detail"][
        "blockers"
    ]
    assert hidden.status_code == 404


def test_independent_review_is_append_only_audited_and_tenant_scoped() -> None:
    tenant = "org_11111111-1111-4111-8111-111111111111"
    other = "org_22222222-2222-4222-8222-222222222222"
    reviewer = "usr_99999999-9999-4999-8999-999999999999"
    project_id, dataset_version_id = create_evidence(tenant)
    designs_endpoint = f"/v1/projects/{project_id}/prediction-designs"
    created = client.post(
        designs_endpoint,
        headers={
            **headers(tenant),
            "Idempotency-Key": "prediction-design-review-0001",
        },
        json=design_payload(dataset_version_id),
    )
    assert created.status_code == 201
    proposal = created.json()
    review_endpoint = f"{designs_endpoint}/{proposal['plan']['plan_id']}"
    decision_endpoint = f"{review_endpoint}/decisions"
    decision_payload = {
        "decision": "approve",
        "actor_roles": ["ml_reviewer"],
        "rationale": "The target and point-in-time feature choices are acceptable.",
    }

    pending = client.get(review_endpoint, headers=headers(tenant))
    self_approval = client.post(
        decision_endpoint,
        headers=headers(tenant),
        json=decision_payload,
    )
    approved = client.post(
        decision_endpoint,
        headers={**headers(tenant), "X-Nunmai-Actor-ID": reviewer},
        json=decision_payload,
    )
    repeated = client.post(
        decision_endpoint,
        headers={**headers(tenant), "X-Nunmai-Actor-ID": reviewer},
        json=decision_payload,
    )

    assert pending.status_code == 200
    assert pending.json()["evaluation"]["status"] == "pending"
    assert self_approval.status_code == 403
    assert "requester cannot" in self_approval.json()["detail"]
    assert approved.status_code == 201
    assert approved.json()["evaluation"]["status"] == "approved"
    assert len(approved.json()["decisions"]) == 1
    assert repeated.status_code == 201
    assert repeated.json()["decisions"] == approved.json()["decisions"]

    changed = {**decision_payload, "rationale": "A different immutable rationale is submitted."}
    conflict = client.post(
        decision_endpoint,
        headers={**headers(tenant), "X-Nunmai-Actor-ID": reviewer},
        json=changed,
    )
    hidden = client.get(review_endpoint, headers=headers(other))
    refreshed = client.get(review_endpoint, headers=headers(tenant))
    events = client.get("/v1/audit-events", headers=headers(tenant)).json()

    assert conflict.status_code == 409
    assert hidden.status_code == 404
    assert refreshed.json()["evaluation"]["status"] == "approved"
    assert sum(item["action"] == "approval.decided" for item in events) == 1


def test_review_rejects_unqualified_role_and_service_identity() -> None:
    tenant = "org_11111111-1111-4111-8111-111111111111"
    project_id, dataset_version_id = create_evidence(tenant)
    created = client.post(
        f"/v1/projects/{project_id}/prediction-designs",
        headers={
            **headers(tenant),
            "Idempotency-Key": "prediction-design-review-0002",
        },
        json=design_payload(dataset_version_id),
    ).json()
    endpoint = (
        f"/v1/projects/{project_id}/prediction-designs/"
        f"{created['plan']['plan_id']}/decisions"
    )
    payload = {
        "decision": "approve",
        "actor_roles": ["data_owner"],
        "rationale": "I reviewed the requested prediction design evidence.",
    }

    wrong_role = client.post(
        endpoint,
        headers={
            **headers(tenant),
            "X-Nunmai-Actor-ID": "usr_77777777-7777-4777-8777-777777777777",
        },
        json=payload,
    )
    service_actor = client.post(
        endpoint,
        headers={
            **headers(tenant),
            "X-Nunmai-Actor-ID": "svc_77777777-7777-4777-8777-777777777777",
        },
        json={**payload, "actor_roles": ["ml_reviewer"]},
    )

    assert wrong_role.status_code == 403
    assert "required role" in wrong_role.json()["detail"]
    assert service_actor.status_code == 403


def test_only_an_approved_design_can_publish_prepared_partitions() -> None:
    tenant = "org_11111111-1111-4111-8111-111111111111"
    other = "org_22222222-2222-4222-8222-222222222222"
    reviewer = "usr_99999999-9999-4999-8999-999999999999"
    project_id, dataset_version_id = create_evidence(tenant)
    created = client.post(
        f"/v1/projects/{project_id}/prediction-designs",
        headers={
            **headers(tenant),
            "Idempotency-Key": "prediction-design-prepare-api-0001",
        },
        json=design_payload(dataset_version_id),
    ).json()
    plan_id = created["plan"]["plan_id"]
    endpoint = f"/v1/projects/{project_id}/prediction-designs/{plan_id}/preparations"
    preparation_headers = {
        **headers(tenant, "corr-prepare-api"),
        "Idempotency-Key": "prepared-dataset-api-0001",
    }

    pending = client.post(endpoint, headers=preparation_headers)
    assert pending.status_code == 403

    approved = client.post(
        f"/v1/projects/{project_id}/prediction-designs/{plan_id}/decisions",
        headers={**headers(tenant), "X-Nunmai-Actor-ID": reviewer},
        json={
            "decision": "approve",
            "actor_roles": ["ml_reviewer"],
            "rationale": "The target and prediction-time fields are acceptable.",
        },
    )
    assert approved.status_code == 201

    prepared = client.post(endpoint, headers=preparation_headers)
    repeated = client.post(endpoint, headers=preparation_headers)
    listed = client.get(
        f"/v1/projects/{project_id}/preparations",
        headers=headers(tenant),
    )
    hidden = client.post(
        endpoint,
        headers={
            **headers(other),
            "Idempotency-Key": "prepared-dataset-api-other-0001",
        },
    )

    assert prepared.status_code == 201
    assert repeated.status_code == 201
    assert repeated.json() == prepared.json()
    manifest = prepared.json()
    assert manifest["output_row_count"] == 30
    assert {item["kind"] for item in manifest["partitions"]} == {
        "train",
        "validation",
        "test",
    }
    assert listed.status_code == 200
    assert listed.json() == [manifest]
    assert hidden.status_code == 404
    events = client.get("/v1/audit-events", headers=headers(tenant)).json()
    assert sum(item["action"] == "preparation.completed" for item in events) == 1


def test_approved_preparation_trains_and_registers_one_retained_baseline() -> None:
    tenant = "org_11111111-1111-4111-8111-111111111111"
    other = "org_22222222-2222-4222-8222-222222222222"
    reviewer = "usr_99999999-9999-4999-8999-999999999999"
    project_id, dataset_version_id = create_evidence(tenant)
    design = client.post(
        f"/v1/projects/{project_id}/prediction-designs",
        headers={
            **headers(tenant),
            "Idempotency-Key": "prediction-design-baseline-api-0001",
        },
        json=design_payload(dataset_version_id),
    ).json()
    plan_id = design["plan"]["plan_id"]
    decision = client.post(
        f"/v1/projects/{project_id}/prediction-designs/{plan_id}/decisions",
        headers={**headers(tenant), "X-Nunmai-Actor-ID": reviewer},
        json={
            "decision": "approve",
            "actor_roles": ["ml_reviewer"],
            "rationale": "The baseline may use this governed prediction design.",
        },
    )
    assert decision.status_code == 201
    prepared = client.post(
        f"/v1/projects/{project_id}/prediction-designs/{plan_id}/preparations",
        headers={
            **headers(tenant),
            "Idempotency-Key": "prepared-baseline-api-0001",
        },
    )
    assert prepared.status_code == 201
    preparation_run_id = prepared.json()["preparation_run_id"]
    endpoint = (
        f"/v1/projects/{project_id}/preparations/"
        f"{preparation_run_id}/baseline"
    )
    baseline_headers = {
        **headers(tenant, "corr-baseline-api"),
        "Idempotency-Key": "logistic-baseline-api-0001",
    }

    first = client.post(endpoint, headers=baseline_headers)
    repeated = client.post(endpoint, headers=baseline_headers)
    alternate_key = client.post(
        endpoint,
        headers={
            **headers(tenant, "corr-baseline-api"),
            "Idempotency-Key": "logistic-baseline-api-0002",
        },
    )
    listed = client.get(
        f"/v1/projects/{project_id}/baseline-experiments",
        headers=headers(tenant),
    )
    hidden = client.post(
        endpoint,
        headers={
            **headers(other),
            "Idempotency-Key": "logistic-baseline-other-0001",
        },
    )

    assert first.status_code == 201
    assert repeated.status_code == 201
    assert alternate_key.status_code == 201
    assert repeated.json() == first.json()
    assert alternate_key.json() == first.json()
    manifest = first.json()
    assert manifest["algorithm"] == "logistic"
    assert manifest["model_state"] == "registered"
    assert manifest["test_evaluated_once"] is True
    assert manifest["threshold_selected_on"] == "validation"
    assert {item["partition"] for item in manifest["metrics"]} == {
        "train",
        "validation",
        "test",
    }
    assert listed.status_code == 200
    assert listed.json() == [manifest]
    assert hidden.status_code == 404
    events = client.get("/v1/audit-events", headers=headers(tenant)).json()
    assert sum(item["action"] == "model.registered" for item in events) == 1


def test_baseline_tracking_failure_does_not_register_or_audit_model() -> None:
    class FailingTracker:
        backend_name = ExperimentTrackingBackend.MLFLOW_REST

        def get_experiment(
            self,
            manifest_uri: str,
        ) -> BaselineExperimentManifest | None:
            del manifest_uri
            return None

        def publish_experiment(
            self,
            manifest: BaselineExperimentManifest,
        ) -> BaselineExperimentManifest:
            del manifest
            raise ExperimentTrackingError("mlflow_unavailable")

    tenant = "org_11111111-1111-4111-8111-111111111111"
    reviewer = "usr_99999999-9999-4999-8999-999999999999"
    project_id, dataset_version_id = create_evidence(tenant)
    design = client.post(
        f"/v1/projects/{project_id}/prediction-designs",
        headers={
            **headers(tenant),
            "Idempotency-Key": "prediction-design-tracking-failure-0001",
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
            "rationale": "The tracking failure path may execute this approved plan.",
        },
    )
    assert approved.status_code == 201
    prepared = client.post(
        f"/v1/projects/{project_id}/prediction-designs/{plan_id}/preparations",
        headers={
            **headers(tenant),
            "Idempotency-Key": "prepared-tracking-failure-0001",
        },
    )
    assert prepared.status_code == 201
    app.dependency_overrides[get_experiment_tracker] = lambda: FailingTracker()

    response = client.post(
        f"/v1/projects/{project_id}/preparations/"
        f"{prepared.json()['preparation_run_id']}/baseline",
        headers={
            **headers(tenant),
            "Idempotency-Key": "baseline-tracking-failure-0001",
        },
    )

    assert response.status_code == 503
    assert response.json()["detail"] == {
        "code": "experiment_tracking_failed",
        "blockers": ["mlflow_unavailable"],
    }
    listed = client.get(
        f"/v1/projects/{project_id}/baseline-experiments",
        headers=headers(tenant),
    )
    assert listed.json() == []
    events = client.get("/v1/audit-events", headers=headers(tenant)).json()
    assert sum(item["action"] == "model.registered" for item in events) == 0
