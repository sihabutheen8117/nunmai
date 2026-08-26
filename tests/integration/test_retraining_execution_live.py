"""Live PostgreSQL/SeaweedFS acceptance for governed retraining comparison."""

from io import BytesIO
import os

import psycopg
import pyarrow.parquet as pq
import pytest

from nunmai_adapters.artifacts import S3ArtifactStore
from nunmai_adapters.monitoring import MonitoringEngineResult
from nunmai_api.artifact_dependencies import get_artifact_store
from nunmai_api.candidate_dependencies import get_candidate_trainer
from nunmai_api.main import app
from nunmai_api.monitoring_dependencies import get_monitoring_engine
from nunmai_api.packaging_dependencies import get_model_packager
from nunmai_api.postgres_repository import PostgresRepository
from nunmai_api.repository import get_repository
from nunmai_contracts.identifiers import new_id
from scripts.bootstrap_organization import bootstrap_organization
from tests.api.test_monitoring_api import (
    _successful_batch,
    client,
)
from tests.api.test_projects import headers
from tests.domain.test_candidate import FakeCandidateTrainer
from tests.domain.test_model_package import FakeModelPackager


class InverseMonitoringEngine:
    def run(self, **kwargs) -> MonitoringEngineResult:
        assert kwargs["probabilities"].tolist() == [0.2, 0.8]
        return MonitoringEngineResult(
            engine="evidently",
            engine_version="0.7.21-test",
            snapshot_json=b'{"engine":"evidently","fixture":"inverse"}\n',
        )


def _inverse_label_csv(prediction_ids: list[str]) -> bytes:
    return (
        "prediction_id,observed_label,observed_at\n"
        f"{prediction_ids[0]},1,2026-08-25T10:00:00+00:00\n"
        f"{prediction_ids[1]},0,2026-08-25T10:05:00Z\n"
    ).encode()


@pytest.mark.integration
def test_retraining_comparison_persists_through_postgres_and_s3() -> None:
    database_url = os.getenv("NUNMAI_TEST_DATABASE_URL", "").strip()
    admin_database_url = os.getenv("NUNMAI_TEST_ADMIN_DATABASE_URL", "").strip()
    s3_endpoint = os.getenv("NUNMAI_TEST_S3_ENDPOINT_URL", "").strip()
    s3_bucket = os.getenv("NUNMAI_TEST_S3_BUCKET", "").strip()
    s3_access_key = os.getenv("NUNMAI_TEST_S3_ACCESS_KEY_ID", "").strip()
    s3_secret_key = os.getenv("NUNMAI_TEST_S3_SECRET_ACCESS_KEY", "").strip()
    if not database_url or not admin_database_url or not s3_endpoint:
        pytest.skip("Set the live PostgreSQL and S3 integration variables")
    if not s3_bucket or not s3_access_key or not s3_secret_key:
        pytest.fail("The live S3 bucket and credentials must be configured together")

    tenant = new_id("org")
    bootstrap_actor = new_id("usr")
    with psycopg.connect(admin_database_url) as connection:
        assert bootstrap_organization(
            connection,
            organization_id=tenant,
            name=f"Retraining acceptance {tenant[-8:]}",
            actor_id=bootstrap_actor,
        )

    repository = PostgresRepository(database_url)
    artifact_store = S3ArtifactStore(
        endpoint=s3_endpoint,
        bucket=s3_bucket,
        access_key_id=s3_access_key,
        secret_access_key=s3_secret_key,
        region=os.getenv("NUNMAI_TEST_S3_REGION", "us-east-1"),
        timeout_seconds=5,
    )
    app.dependency_overrides[get_repository] = lambda: repository
    app.dependency_overrides[get_artifact_store] = lambda: artifact_store

    project_id, prediction = _successful_batch(tenant)
    downloaded = client.get(
        f"/v1/projects/{project_id}/batch-predictions/"
        f"{prediction['batch_job_id']}/download",
        headers=headers(tenant),
    )
    assert downloaded.status_code == 200, downloaded.text
    prediction_ids = pq.read_table(BytesIO(downloaded.content)).column(
        "prediction_id"
    ).to_pylist()

    labels = client.post(
        f"/v1/projects/{project_id}/batch-predictions/"
        f"{prediction['batch_job_id']}/labels",
        headers={
            **headers(tenant, "corr-live-retraining-labels"),
            "Idempotency-Key": "live-retraining-labels-0001",
            "Content-Type": "text/csv",
        },
        content=_inverse_label_csv(prediction_ids),
    )
    assert labels.status_code == 201, labels.text

    app.dependency_overrides[get_monitoring_engine] = lambda: InverseMonitoringEngine()
    report = client.post(
        f"/v1/projects/{project_id}/label-batches/"
        f"{labels.json()['label_batch_id']}/monitoring-reports",
        headers={
            **headers(tenant, "corr-live-retraining-report"),
            "Idempotency-Key": "live-retraining-report-0001",
        },
    )
    assert report.status_code == 201, report.text
    report_id = report.json()["monitoring_report_id"]

    evaluation = client.post(
        f"/v1/projects/{project_id}/monitoring-reports/{report_id}/alert-evaluations",
        headers={
            **headers(tenant, "corr-live-retraining-alert"),
            "Idempotency-Key": "live-retraining-alert-0001",
        },
    )
    assert evaluation.status_code == 201, evaluation.text
    proposal = evaluation.json()["retraining_proposal"]
    assert proposal is not None
    proposal_id = proposal["proposal_id"]
    proposal_endpoint = (
        f"/v1/projects/{project_id}/retraining-proposals/{proposal_id}"
    )

    reviewer = "usr_77777777-7777-4777-8777-777777777777"
    decision = client.post(
        f"{proposal_endpoint}/decisions",
        headers={
            **headers(tenant, "corr-live-retraining-review"),
            "X-Nunmai-Actor-ID": reviewer,
        },
        json={
            "schema_version": "1.0.0",
            "decision": "approve",
            "actor_roles": ["ml_reviewer"],
            "rationale": "The live alert evidence warrants one governed comparison.",
        },
    )
    assert decision.status_code == 201, decision.text

    trainer = FakeCandidateTrainer()
    app.dependency_overrides[get_candidate_trainer] = lambda: trainer
    operations_headers = {
        **headers(tenant, "corr-live-retraining-execution"),
        "X-Nunmai-Actor-ID": "usr_66666666-6666-4666-8666-666666666666",
        "Idempotency-Key": "live-retraining-comparison-0001",
    }
    comparison = client.post(
        f"{proposal_endpoint}/comparisons",
        headers=operations_headers,
        json={
            "schema_version": "1.0.0",
            "actor_roles": ["operations_approver"],
            "rationale": "Authorize one bounded train-and-compare execution only.",
        },
    )
    replay = client.post(
        f"{proposal_endpoint}/comparisons",
        headers=operations_headers,
        json={
            "schema_version": "1.0.0",
            "actor_roles": ["operations_approver"],
            "rationale": "Authorize one bounded train-and-compare execution only.",
        },
    )
    assert comparison.status_code == 201, comparison.text
    assert replay.status_code == 201, replay.text
    assert replay.json() == comparison.json()
    assert trainer.calls == 1
    retained = comparison.json()
    assert retained["outcome"] == "comparison_passed", {
        "incumbent": retained["incumbent_metrics"],
        "challenger": retained["challenger_metrics"],
        "reasons": retained["outcome_reasons"],
        "primary": retained["primary_metric_passed"],
        "calibration": retained["calibration_passed"],
        "latency": retained["latency_passed"],
    }
    assert retained["monitoring_window_used_for_training"] is False
    assert retained["candidate_acceptance_authorized"] is False
    assert retained["promotion_authorized"] is False
    assert retained["traffic_authorized"] is False

    candidate_endpoint = (
        f"/v1/projects/{project_id}/retraining-comparisons/"
        f"{retained['comparison_id']}/candidate"
    )
    candidate = client.post(
        candidate_endpoint,
        headers={
            **operations_headers,
            "Idempotency-Key": "live-retrained-candidate-0001",
        },
        json={
            "schema_version": "1.0.0",
            "actor_roles": ["operations_approver"],
            "rationale": "Nominate the passing live challenger for independent review.",
        },
    )
    assert candidate.status_code == 201, candidate.text
    assert candidate.json()["model_state"] == "candidate"
    acceptance_endpoint = f"{candidate_endpoint}/acceptance"
    accepted = client.post(
        f"{acceptance_endpoint}/decisions",
        headers={
            **headers(tenant, "corr-live-retrained-acceptance"),
            "X-Nunmai-Actor-ID": "usr_55555555-5555-4555-8555-555555555555",
        },
        json={
            "schema_version": "1.0.0",
            "decision": "approve",
            "actor_roles": ["ml_reviewer"],
            "rationale": "The passing live shared-window evidence supports acceptance.",
        },
    )
    assert accepted.status_code == 201, accepted.text
    assert accepted.json()["model_state"] == "accepted"
    assert accepted.json()["candidate"]["packaging_authorized"] is False
    assert accepted.json()["candidate"]["promotion_authorized"] is False
    assert accepted.json()["candidate"]["traffic_authorized"] is False

    packager = FakeModelPackager()
    app.dependency_overrides[get_model_packager] = lambda: packager
    package_headers = {
        **headers(tenant, "corr-live-retrained-package"),
        "Idempotency-Key": "live-retrained-package-0001",
    }
    package = client.post(candidate_endpoint + "/package", headers=package_headers)
    replayed_package = client.post(
        candidate_endpoint + "/package",
        headers=package_headers,
    )
    assert package.status_code == 201, package.text
    assert replayed_package.status_code == 201, replayed_package.text
    assert replayed_package.json() == package.json()
    assert packager.calls == 1
    packaged = package.json()
    assert packaged["state"] == "package_validated"
    assert packaged["candidate_id"] == candidate.json()["candidate_id"]
    assert packaged["source_model_sha256"] == retained[
        "challenger_model_artifact"
    ]["sha256"]
    assert packaged["promotion_authorized"] is False
    assert packaged["champion_alias_changed"] is False
    assert packaged["production_traffic_authorized"] is False

    package_list = client.get(
        f"/v1/projects/{project_id}/retrained-model-packages",
        headers=headers(tenant),
    )
    assert package_list.status_code == 200, package_list.text
    assert package_list.json() == [packaged]

    other_tenant = new_id("org")
    hidden = client.get(
        f"/v1/projects/{project_id}/retraining-comparisons/"
        f"{retained['comparison_id']}",
        headers=headers(other_tenant),
    )
    assert hidden.status_code == 404
    hidden_packages = client.get(
        f"/v1/projects/{project_id}/retrained-model-packages",
        headers=headers(other_tenant),
    )
    assert hidden_packages.status_code == 404

    with psycopg.connect(admin_database_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT relrowsecurity, relforcerowsecurity
                FROM pg_class
                WHERE oid = 'retraining_candidate_comparisons'::regclass
                """
            )
            assert cursor.fetchone() == (True, True)
            cursor.execute(
                """
                SELECT data_type
                FROM information_schema.columns
                WHERE table_name = 'retraining_candidate_comparisons'
                  AND column_name = 'authorization_manifest'
                """
            )
            assert cursor.fetchone() == ("jsonb",)
            for table_name in (
                "retrained_challenger_candidates",
                "retrained_candidate_acceptance_transitions",
                "retrained_model_packages",
            ):
                cursor.execute(
                    """
                    SELECT relrowsecurity, relforcerowsecurity
                    FROM pg_class
                    WHERE oid = %s::regclass
                    """,
                    (table_name,),
                )
                assert cursor.fetchone() == (True, True)
