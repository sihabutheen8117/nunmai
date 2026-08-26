from io import BytesIO

import pyarrow.parquet as pq
from fastapi.testclient import TestClient

from nunmai_adapters.monitoring import MonitoringEngineResult
from nunmai_api.batch_prediction_dependencies import get_batch_prediction_runtime
from nunmai_api.candidate_dependencies import get_candidate_trainer
from nunmai_api.main import app
from nunmai_api.monitoring_dependencies import get_monitoring_engine
from nunmai_contracts.monitoring import DelayedLabelBatchManifest
from tests.api.test_batch_execution_api import _submit
from tests.api.test_batch_prediction_api import _validated_package
from tests.api.test_projects import headers
from tests.domain.test_batch_prediction import FakeBatchPredictionRuntime, batch_csv
from tests.domain.test_candidate import FakeCandidateTrainer


client = TestClient(app)


class FakeMonitoringEngine:
    def __init__(self) -> None:
        self.calls = 0

    def run(
        self,
        *,
        reference_features,
        current_features,
        feature_columns,
        labels,
        probabilities,
        predicted_labels,
        threshold,
    ) -> MonitoringEngineResult:
        self.calls += 1
        assert reference_features.shape[1] == current_features.shape[1]
        assert reference_features.shape[1] == len(feature_columns)
        assert labels.tolist() == [0.0, 1.0]
        assert probabilities.tolist() == [0.2, 0.8]
        assert predicted_labels.tolist() == [False, True]
        assert 0 <= threshold <= 1
        return MonitoringEngineResult(
            engine="evidently",
            engine_version="0.7.21-test",
            snapshot_json=b'{"engine":"evidently","fixture":true}\n',
        )


def _successful_batch(tenant: str, runtime=None) -> tuple[str, dict]:
    project_id, package = _validated_package(tenant)
    app.dependency_overrides[get_batch_prediction_runtime] = (
        lambda: runtime or FakeBatchPredictionRuntime()
    )
    response = _submit(
        tenant,
        project_id,
        package,
        batch_csv(package["serving_input_columns"]),
        "monitoring-batch-api-0001",
    )
    assert response.status_code == 201, response.text
    assert response.json()["state"] == "succeeded"
    return project_id, response.json()["result"]


def _label_csv(prediction_ids: list[str]) -> bytes:
    return (
        "prediction_id,observed_label,observed_at\n"
        f"{prediction_ids[0]},0,2026-08-25T10:00:00+00:00\n"
        f"{prediction_ids[1]},1,2026-08-25T10:05:00Z\n"
    ).encode()


def _one_label_csv(prediction_id: str, label: int, minute: int) -> bytes:
    return (
        "prediction_id,observed_label,observed_at\n"
        f"{prediction_id},{label},2026-08-25T10:{minute:02d}:00Z\n"
    ).encode()


def test_delayed_labels_and_monitoring_report_are_immutable_and_tenant_scoped() -> None:
    tenant = "org_11111111-1111-4111-8111-111111111111"
    other = "org_22222222-2222-4222-8222-222222222222"
    project_id, prediction = _successful_batch(tenant)
    downloaded = client.get(
        f"/v1/projects/{project_id}/batch-predictions/"
        f"{prediction['batch_job_id']}/download",
        headers=headers(tenant),
    )
    output = pq.read_table(BytesIO(downloaded.content))
    prediction_ids = output.column("prediction_id").to_pylist()
    label_body = _label_csv(prediction_ids)
    label_endpoint = (
        f"/v1/projects/{project_id}/batch-predictions/"
        f"{prediction['batch_job_id']}/labels"
    )
    label_headers = {
        **headers(tenant, "corr-labels-api"),
        "Idempotency-Key": "delayed-label-api-0001",
        "Content-Type": "text/csv",
    }

    first = client.post(label_endpoint, headers=label_headers, content=label_body)
    repeated = client.post(label_endpoint, headers=label_headers, content=label_body)
    assert first.status_code == 201, first.text
    assert repeated.status_code == 201
    assert repeated.json() == first.json()
    labels = first.json()
    assert labels["coverage"] == {
        "prediction_count": 2,
        "labeled_count": 2,
        "coverage": 1.0,
    }
    assert labels["positive_count"] == 1
    assert "prediction_id" not in str(labels)
    legacy_payload = dict(labels)
    legacy_payload["schema_version"] = "1.0.0"
    for field in (
        "sequence_number",
        "previous_label_batch_id",
        "previous_label_manifest_sha256",
        "cumulative_coverage",
    ):
        legacy_payload.pop(field)
    legacy = DelayedLabelBatchManifest.model_validate(legacy_payload)
    assert "sequence_number" not in legacy.model_dump(mode="json")

    changed = client.post(
        label_endpoint,
        headers=label_headers,
        content=label_body.replace(b",1,", b",0,"),
    )
    assert changed.status_code == 422
    assert "label_idempotency_mismatch" in changed.text
    hidden = client.get(
        f"/v1/projects/{project_id}/label-batches/{labels['label_batch_id']}",
        headers=headers(other),
    )
    assert hidden.status_code == 404

    engine = FakeMonitoringEngine()
    app.dependency_overrides[get_monitoring_engine] = lambda: engine
    report_endpoint = (
        f"/v1/projects/{project_id}/label-batches/{labels['label_batch_id']}"
        "/monitoring-reports"
    )
    report_headers = {
        **headers(tenant, "corr-monitoring-api"),
        "Idempotency-Key": "monitoring-report-api-0001",
    }
    report = client.post(report_endpoint, headers=report_headers)
    report_again = client.post(report_endpoint, headers=report_headers)
    assert report.status_code == 201, report.text
    assert report_again.status_code == 201
    assert report_again.json() == report.json()
    assert engine.calls == 1
    payload = report.json()
    assert payload["engine"] == "evidently"
    assert payload["performance"]["row_count"] == 2
    assert payload["performance"]["metrics"][0]["metric"] == "roc_auc"
    assert payload["label_coverage"] == 1.0
    assert payload["raw_rows_logged"] is False
    assert "prediction_id" not in str(payload)

    events = client.get("/v1/audit-events", headers=headers(tenant)).json()
    label_event = next(item for item in events if item["action"] == "label.batch_ingested")
    report_event = next(
        item for item in events if item["action"] == "monitoring.report_created"
    )
    assert label_event["previous_event_id"] is not None
    assert report_event["previous_event_id"] == label_event["id"]


def test_labels_reject_unknown_predictions_and_report_requires_both_classes() -> None:
    tenant = "org_11111111-1111-4111-8111-111111111111"
    project_id, prediction = _successful_batch(tenant)
    endpoint = (
        f"/v1/projects/{project_id}/batch-predictions/"
        f"{prediction['batch_job_id']}/labels"
    )
    invalid = client.post(
        endpoint,
        headers={
            **headers(tenant),
            "Idempotency-Key": "delayed-label-api-0002",
            "Content-Type": "text/csv",
        },
        content=(
            "prediction_id,observed_label,observed_at\n"
            "prd_99999999-9999-4999-8999-999999999999,1,2026-08-25T10:00:00Z\n"
        ).encode(),
    )
    assert invalid.status_code == 422
    assert "label_prediction_id_unknown" in invalid.text

    downloaded = client.get(
        f"/v1/projects/{project_id}/batch-predictions/"
        f"{prediction['batch_job_id']}/download",
        headers=headers(tenant),
    )
    prediction_ids = pq.read_table(BytesIO(downloaded.content)).column(
        "prediction_id"
    ).to_pylist()
    one_class = (
        "prediction_id,observed_label,observed_at\n"
        f"{prediction_ids[0]},0,2026-08-25T10:00:00Z\n"
        f"{prediction_ids[1]},0,2026-08-25T10:05:00Z\n"
    ).encode()
    accepted = client.post(
        endpoint,
        headers={
            **headers(tenant),
            "Idempotency-Key": "delayed-label-api-0003",
            "Content-Type": "text/csv",
        },
        content=one_class,
    )
    assert accepted.status_code == 201
    app.dependency_overrides[get_monitoring_engine] = lambda: FakeMonitoringEngine()
    blocked = client.post(
        f"/v1/projects/{project_id}/label-batches/"
        f"{accepted.json()['label_batch_id']}/monitoring-reports",
        headers={
            **headers(tenant),
            "Idempotency-Key": "monitoring-report-api-0002",
        },
    )
    assert blocked.status_code == 422
    assert "monitoring_labels_require_both_classes" in blocked.text


def test_incremental_labels_are_disjoint_chained_and_monitored_cumulatively() -> None:
    tenant = "org_11111111-1111-4111-8111-111111111111"
    project_id, prediction = _successful_batch(tenant)
    downloaded = client.get(
        f"/v1/projects/{project_id}/batch-predictions/"
        f"{prediction['batch_job_id']}/download",
        headers=headers(tenant),
    )
    prediction_ids = pq.read_table(BytesIO(downloaded.content)).column(
        "prediction_id"
    ).to_pylist()
    endpoint = (
        f"/v1/projects/{project_id}/batch-predictions/"
        f"{prediction['batch_job_id']}/labels"
    )

    first = client.post(
        endpoint,
        headers={
            **headers(tenant, "corr-label-increment-1"),
            "Idempotency-Key": "label-increment-api-0001",
            "Content-Type": "text/csv",
        },
        content=_one_label_csv(prediction_ids[0], 0, 0),
    )
    assert first.status_code == 201, first.text
    first_label = first.json()
    assert first_label["sequence_number"] == 1
    assert first_label["previous_label_batch_id"] is None
    assert first_label["coverage"]["coverage"] == 0.5
    assert first_label["cumulative_coverage"]["coverage"] == 0.5

    overlap = client.post(
        endpoint,
        headers={
            **headers(tenant, "corr-label-increment-overlap"),
            "Idempotency-Key": "label-increment-api-overlap",
            "Content-Type": "text/csv",
        },
        content=_one_label_csv(prediction_ids[0], 1, 2),
    )
    assert overlap.status_code == 422
    assert "label_prediction_already_labeled" in overlap.text

    second = client.post(
        endpoint,
        headers={
            **headers(tenant, "corr-label-increment-2"),
            "Idempotency-Key": "label-increment-api-0002",
            "Content-Type": "text/csv",
        },
        content=_one_label_csv(prediction_ids[1], 1, 5),
    )
    assert second.status_code == 201, second.text
    second_label = second.json()
    assert second_label["sequence_number"] == 2
    assert second_label["previous_label_batch_id"] == first_label["label_batch_id"]
    assert second_label["previous_label_manifest_sha256"] is not None
    assert second_label["coverage"]["coverage"] == 0.5
    assert second_label["cumulative_coverage"]["coverage"] == 1.0

    engine = FakeMonitoringEngine()
    app.dependency_overrides[get_monitoring_engine] = lambda: engine
    report = client.post(
        f"/v1/projects/{project_id}/label-batches/"
        f"{second_label['label_batch_id']}/monitoring-reports",
        headers={
            **headers(tenant, "corr-monitoring-incremental"),
            "Idempotency-Key": "monitoring-increment-api-0001",
        },
    )
    assert report.status_code == 201, report.text
    payload = report.json()
    assert engine.calls == 1
    assert payload["label_batch_ids"] == [
        first_label["label_batch_id"],
        second_label["label_batch_id"],
    ]
    assert len(payload["label_manifest_sha256s"]) == 2
    assert payload["labeled_row_count"] == 2
    assert payload["label_coverage"] == 1.0

    events = client.get("/v1/audit-events", headers=headers(tenant)).json()
    first_event = next(
        item
        for item in events
        if item["action"] == "label.batch_ingested"
        and item["resource_id"] == first_label["label_batch_id"]
    )
    second_event = next(
        item
        for item in events
        if item["action"] == "label.batch_ingested"
        and item["resource_id"] == second_label["label_batch_id"]
    )
    assert second_event["previous_event_id"] == first_event["id"]


def test_monitoring_alerts_create_only_a_pending_retraining_proposal() -> None:
    tenant = "org_11111111-1111-4111-8111-111111111111"
    other = "org_22222222-2222-4222-8222-222222222222"
    project_id, prediction = _successful_batch(tenant)
    downloaded = client.get(
        f"/v1/projects/{project_id}/batch-predictions/"
        f"{prediction['batch_job_id']}/download",
        headers=headers(tenant),
    )
    prediction_ids = pq.read_table(BytesIO(downloaded.content)).column(
        "prediction_id"
    ).to_pylist()
    labels = client.post(
        f"/v1/projects/{project_id}/batch-predictions/"
        f"{prediction['batch_job_id']}/labels",
        headers={
            **headers(tenant, "corr-alert-labels"),
            "Idempotency-Key": "monitoring-alert-labels-0001",
            "Content-Type": "text/csv",
        },
        content=_label_csv(prediction_ids),
    )
    assert labels.status_code == 201, labels.text
    app.dependency_overrides[get_monitoring_engine] = lambda: FakeMonitoringEngine()
    report = client.post(
        f"/v1/projects/{project_id}/label-batches/"
        f"{labels.json()['label_batch_id']}/monitoring-reports",
        headers={
            **headers(tenant, "corr-alert-report"),
            "Idempotency-Key": "monitoring-alert-report-0001",
        },
    )
    assert report.status_code == 201, report.text
    report_id = report.json()["monitoring_report_id"]
    endpoint = (
        f"/v1/projects/{project_id}/monitoring-reports/{report_id}"
        "/alert-evaluations"
    )
    alert_headers = {
        **headers(tenant, "corr-alert-evaluation"),
        "Idempotency-Key": "monitoring-alert-evaluation-0001",
    }
    first = client.post(endpoint, headers=alert_headers)
    repeated = client.post(endpoint, headers=alert_headers)
    assert first.status_code == 201, first.text
    assert repeated.status_code == 201
    assert repeated.json() == first.json()
    evaluation = first.json()
    assert "dataset_drift_share" in {
        item["metric"] for item in evaluation["alerts"]
    }
    proposal = evaluation["retraining_proposal"]
    assert proposal["proposal_status"] == "pending_review"
    assert proposal["approval_request"]["kind"] == "retraining_proposal"
    assert proposal["approval_request"]["policy"]["allow_requester_decision"] is False
    assert proposal["training_authorized"] is False
    assert proposal["promotion_authorized"] is False
    assert proposal["traffic_authorized"] is False
    assert proposal["automatic_execution"] is False
    assert evaluation["raw_rows_logged"] is False

    conflicting = client.post(
        endpoint,
        headers={
            **headers(tenant, "corr-alert-second-key"),
            "Idempotency-Key": "monitoring-alert-evaluation-0002",
        },
    )
    assert conflicting.status_code == 409
    listed = client.get(
        f"/v1/projects/{project_id}/monitoring-alert-evaluations",
        headers=headers(tenant),
    )
    assert listed.status_code == 200
    assert listed.json() == [evaluation]
    hidden = client.get(
        f"/v1/projects/{project_id}/monitoring-alert-evaluations/"
        f"{evaluation['evaluation_id']}",
        headers=headers(other),
    )
    assert hidden.status_code == 404

    proposal_id = proposal["proposal_id"]
    review_endpoint = (
        f"/v1/projects/{project_id}/retraining-proposals/{proposal_id}"
    )
    self_decision = client.post(
        f"{review_endpoint}/decisions",
        headers=headers(tenant, "corr-retraining-self-review"),
        json={
            "schema_version": "1.0.0",
            "decision": "approve",
            "actor_roles": ["ml_reviewer"],
            "rationale": "The requester should not be able to approve this proposal.",
        },
    )
    assert self_decision.status_code == 403
    reviewer = "usr_77777777-7777-4777-8777-777777777777"
    reviewer_headers = {
        **headers(tenant, "corr-retraining-review"),
        "X-Nunmai-Actor-ID": reviewer,
    }
    pending = client.get(review_endpoint, headers=reviewer_headers)
    assert pending.status_code == 200, pending.text
    pending_review = pending.json()
    assert pending_review["disposition"] == "pending_review"
    assert pending_review["candidate_comparison_requested"] is False
    requirements = pending_review["comparison_requirements"]
    assert requirements["comparison_window_id"] == report_id
    assert requirements["incumbent_model_version_id"] == proposal["model_version_id"]
    assert requirements["primary_metric"] == "roc_auc"
    assert requirements["minimum_labeled_row_count"] == 2
    assert requirements["minimum_label_coverage"] == 1.0
    assert requirements["requires_shared_evaluation_window"] is True
    assert requirements["requires_candidate_acceptance"] is True
    assert requirements["requires_production_promotion"] is True
    assert requirements["training_authorized"] is False
    assert requirements["candidate_acceptance_authorized"] is False
    assert requirements["promotion_authorized"] is False
    assert requirements["traffic_authorized"] is False
    decision_body = {
        "schema_version": "1.0.0",
        "decision": "approve",
        "actor_roles": ["ml_reviewer"],
        "rationale": "The alert evidence justifies requesting a shared-window candidate comparison.",
    }
    approved = client.post(
        f"{review_endpoint}/decisions",
        headers=reviewer_headers,
        json=decision_body,
    )
    repeated_decision = client.post(
        f"{review_endpoint}/decisions",
        headers=reviewer_headers,
        json=decision_body,
    )
    assert approved.status_code == 201, approved.text
    assert repeated_decision.status_code == 201
    approved_review = approved.json()
    assert approved_review["approval_evaluation"]["status"] == "approved"
    assert approved_review["disposition"] == "candidate_comparison_requested"
    assert approved_review["candidate_comparison_requested"] is True
    assert approved_review["training_authorized"] is False
    assert approved_review["candidate_acceptance_authorized"] is False
    assert approved_review["promotion_authorized"] is False
    assert approved_review["traffic_authorized"] is False
    changed_decision = client.post(
        f"{review_endpoint}/decisions",
        headers=reviewer_headers,
        json={**decision_body, "decision": "reject"},
    )
    assert changed_decision.status_code == 409
    reviews = client.get(
        f"/v1/projects/{project_id}/retraining-proposals",
        headers=reviewer_headers,
    )
    assert reviews.status_code == 200
    assert len(reviews.json()) == 1
    hidden_review = client.get(review_endpoint, headers=headers(other))
    assert hidden_review.status_code == 404

    comparison_endpoint = f"{review_endpoint}/comparisons"
    comparison_body = {
        "schema_version": "1.0.0",
        "actor_roles": ["operations_approver"],
        "rationale": (
            "Authorize one bounded training run and a shared-window comparison only."
        ),
    }
    reviewer_execution = client.post(
        comparison_endpoint,
        headers={
            **reviewer_headers,
            "Idempotency-Key": "retraining-comparison-api-0001",
        },
        json=comparison_body,
    )
    assert reviewer_execution.status_code == 403
    assert "retraining_review_authorizer_must_be_distinct" in reviewer_execution.text

    missing_operations_role = client.post(
        comparison_endpoint,
        headers={
            **headers(tenant, "corr-retraining-execute-role"),
            "X-Nunmai-Actor-ID": "usr_66666666-6666-4666-8666-666666666666",
            "Idempotency-Key": "retraining-comparison-api-role",
        },
        json={
            **comparison_body,
            "actor_roles": ["ml_reviewer"],
        },
    )
    assert missing_operations_role.status_code == 422

    trainer = FakeCandidateTrainer()
    app.dependency_overrides[get_candidate_trainer] = lambda: trainer
    operations_headers = {
        **headers(tenant, "corr-retraining-execute"),
        "X-Nunmai-Actor-ID": "usr_66666666-6666-4666-8666-666666666666",
        "Idempotency-Key": "retraining-comparison-api-0001",
    }
    executed = client.post(
        comparison_endpoint,
        headers=operations_headers,
        json=comparison_body,
    )
    replayed = client.post(
        comparison_endpoint,
        headers=operations_headers,
        json=comparison_body,
    )
    assert executed.status_code == 201, executed.text
    assert replayed.status_code == 201, replayed.text
    assert replayed.json() == executed.json()
    assert trainer.calls == 1
    comparison = executed.json()
    authorization = comparison["authorization"]
    assert authorization["training_authorized"] is True
    assert authorization["comparison_authorized"] is True
    assert authorization["candidate_acceptance_authorized"] is False
    assert authorization["promotion_authorized"] is False
    assert authorization["traffic_authorized"] is False
    assert authorization["automatic_execution"] is False
    assert comparison["training_executed"] is True
    assert comparison["comparison_executed"] is True
    assert comparison["monitoring_window_used_for_training"] is False
    assert comparison["monitoring_window_used_for_selection"] is False
    assert comparison["candidate_acceptance_required"] is True
    assert comparison["candidate_acceptance_authorized"] is False
    assert comparison["promotion_authorized"] is False
    assert comparison["traffic_authorized"] is False
    assert comparison["incumbent_metrics"]["row_count"] == 2
    assert comparison["challenger_metrics"]["row_count"] == 2
    assert comparison["primary_metric_passed"] is False
    assert comparison["outcome"] == "no_go"
    assert all(item not in str(comparison) for item in prediction_ids)

    changed_execution = client.post(
        comparison_endpoint,
        headers=operations_headers,
        json={
            **comparison_body,
            "rationale": "Authorize a materially different comparison request instead.",
        },
    )
    assert changed_execution.status_code == 409
    different_key = client.post(
        comparison_endpoint,
        headers={
            **operations_headers,
            "Idempotency-Key": "retraining-comparison-api-0002",
        },
        json=comparison_body,
    )
    assert different_key.status_code == 409
    listed_comparisons = client.get(
        f"/v1/projects/{project_id}/retraining-comparisons",
        headers=operations_headers,
    )
    assert listed_comparisons.status_code == 200
    assert listed_comparisons.json() == [comparison]
    fetched_comparison = client.get(
        f"/v1/projects/{project_id}/retraining-comparisons/"
        f"{comparison['comparison_id']}",
        headers=operations_headers,
    )
    assert fetched_comparison.status_code == 200
    assert fetched_comparison.json() == comparison
    hidden_comparison = client.get(
        f"/v1/projects/{project_id}/retraining-comparisons/"
        f"{comparison['comparison_id']}",
        headers=headers(other),
    )
    assert hidden_comparison.status_code == 404

    events = client.get("/v1/audit-events", headers=headers(tenant)).json()
    report_event = next(
        item for item in events if item["action"] == "monitoring.report_created"
    )
    evaluation_event = next(
        item for item in events if item["action"] == "monitoring.alerts_evaluated"
    )
    proposal_event = next(
        item for item in events if item["action"] == "retraining.proposal_created"
    )
    approval_event = next(
        item
        for item in events
        if item["action"] == "approval.requested"
        and item["resource_id"]
        == proposal["approval_request"]["approval_id"]
    )
    decision_event = next(
        item
        for item in events
        if item["action"] == "approval.decided"
        and item["resource_id"] == proposal["approval_request"]["approval_id"]
    )
    authorization_event = next(
        item
        for item in events
        if item["action"] == "retraining.execution_authorized"
    )
    comparison_event = next(
        item
        for item in events
        if item["action"] == "retraining.comparison_completed"
    )
    assert evaluation_event["previous_event_id"] == report_event["id"]
    assert proposal_event["previous_event_id"] == evaluation_event["id"]
    assert approval_event["previous_event_id"] == proposal_event["id"]
    assert decision_event["previous_event_id"] == approval_event["id"]
    assert authorization_event["previous_event_id"] == decision_event["id"]
    assert comparison_event["previous_event_id"] == authorization_event["id"]
