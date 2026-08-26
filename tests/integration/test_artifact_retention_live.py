"""Live PostgreSQL/SeaweedFS acceptance for exact orphan sweeping."""

from datetime import UTC, datetime, timedelta
import os

import psycopg
import pytest

from nunmai_adapters.artifacts import S3ArtifactStore
from nunmai_api.artifact_retention_service import ArtifactOrphanSweeper, _audit_event
from nunmai_api.models import AuditEvent, Project, ProjectStatus
from nunmai_api.postgres_repository import PostgresRepository
from nunmai_contracts.artifact_retention import (
    ArtifactOrphanCandidate,
    ArtifactOrphanReason,
)
from nunmai_contracts.governance import (
    AuditAction,
    AuditOutcome,
    ResourceType,
    audit_payload_fingerprint,
)
from nunmai_contracts.identifiers import idempotent_id, new_id
from nunmai_contracts.source_snapshot import contract_fingerprint
from scripts.bootstrap_organization import bootstrap_organization


@pytest.mark.integration
def test_expired_orphan_is_deleted_and_resolved_through_postgres_and_s3() -> None:
    database_url = os.getenv("NUNMAI_TEST_DATABASE_URL", "").strip()
    admin_database_url = os.getenv("NUNMAI_TEST_ADMIN_DATABASE_URL", "").strip()
    endpoint = os.getenv("NUNMAI_TEST_S3_ENDPOINT_URL", "").strip()
    bucket = os.getenv("NUNMAI_TEST_S3_BUCKET", "").strip()
    access_key = os.getenv("NUNMAI_TEST_S3_ACCESS_KEY_ID", "").strip()
    secret_key = os.getenv("NUNMAI_TEST_S3_SECRET_ACCESS_KEY", "").strip()
    if not database_url or not admin_database_url or not endpoint:
        pytest.skip("Set the live PostgreSQL and S3 integration variables")
    if not bucket or not access_key or not secret_key:
        pytest.fail("The live S3 bucket and credentials must be configured together")

    organization_id = new_id("org")
    project_id = new_id("prj")
    actor_id = new_id("usr")
    now = datetime.now(UTC)
    with psycopg.connect(admin_database_url) as connection:
        assert bootstrap_organization(
            connection,
            organization_id=organization_id,
            name=f"Artifact retention {organization_id[-8:]}",
            actor_id=actor_id,
        )

    project = Project(
        id=project_id,
        organization_id=organization_id,
        name="Artifact retention acceptance",
        description="",
        prediction_goal=None,
        status=ProjectStatus.DRAFT,
        created_at=now - timedelta(days=2),
        created_by=actor_id,
    )
    project_event_id = new_id("aud")
    project_event = AuditEvent(
        id=project_event_id,
        organization_id=organization_id,
        actor_id=actor_id,
        action=AuditAction.PROJECT_CREATED,
        resource_type=ResourceType.PROJECT,
        resource_id=project_id,
        resource_evidence_sha256=None,
        outcome=AuditOutcome.SUCCESS,
        occurred_at=project.created_at,
        correlation_id="corr-live-artifact-project",
        reason_code=None,
        policy_version=None,
        previous_event_id=None,
        payload_sha256=audit_payload_fingerprint(
            event_id=project_event_id,
            organization_id=organization_id,
            actor_id=actor_id,
            action=AuditAction.PROJECT_CREATED,
            resource_type=ResourceType.PROJECT,
            resource_id=project_id,
            resource_evidence_sha256=None,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=project.created_at,
            correlation_id="corr-live-artifact-project",
        ),
    )
    repository = PostgresRepository(database_url)
    repository.create_project(project, project_event)
    store = S3ArtifactStore(
        endpoint=endpoint,
        bucket=bucket,
        access_key_id=access_key,
        secret_access_key=secret_key,
        region=os.getenv("NUNMAI_TEST_S3_REGION", "us-east-1"),
        timeout_seconds=5,
    )
    uri = (
        f"nunmai://tenants/{organization_id}/projects/{project_id}/"
        "orphan-acceptance/object.bin"
    )
    stored = store.put_immutable(uri, b"live-orphan-acceptance")
    candidate = ArtifactOrphanCandidate(
        orphan_id=new_id("obj"),
        organization_id=organization_id,
        project_id=project_id,
        artifact_uri=stored.uri,
        artifact_sha256=stored.sha256,
        byte_size=stored.byte_size,
        reason=ArtifactOrphanReason.DELAYED_LABEL_PUBLICATION_RACE,
        source_resource_id=new_id("lbl"),
        discovered_at=now - timedelta(hours=25),
        delete_after=now - timedelta(hours=1),
        created_by="svc_00000000-0000-4000-8000-000000000003",
    )
    registration_event = _audit_event(
        event_id=idempotent_id("aud", candidate.orphan_id, "registered"),
        organization_id=organization_id,
        actor_id=candidate.created_by,
        action=AuditAction.ARTIFACT_ORPHAN_REGISTERED,
        resource_id=candidate.orphan_id,
        evidence_sha256=contract_fingerprint(candidate),
        occurred_at=candidate.discovered_at,
        correlation_id="corr-live-artifact-register",
        reason_code=candidate.reason.value,
        previous_event_id=project_event_id,
    )
    repository.register_artifact_orphans((candidate,), (registration_event,))
    assert repository.list_eligible_artifact_orphans(
        organization_id,
        project_id,
        delete_before=now,
        limit=10,
    ) == [candidate]
    assert repository.list_eligible_artifact_orphans(
        new_id("org"),
        project_id,
        delete_before=now,
        limit=10,
    ) == []

    report = ArtifactOrphanSweeper(
        repository,
        store,
        clock=lambda: now,
    ).sweep(
        organization_id=organization_id,
        project_id=project_id,
        correlation_id="corr-live-artifact-sweep",
    )

    assert report.deleted_count == 1
    assert store.exists(uri) is False
    assert repository.list_eligible_artifact_orphans(
        organization_id,
        project_id,
        delete_before=now + timedelta(days=1),
        limit=10,
    ) == []
    with psycopg.connect(admin_database_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT outcome, artifact_deleted FROM artifact_orphan_resolutions "
                "WHERE orphan_id = %s",
                (candidate.orphan_id,),
            )
            assert cursor.fetchone() == ("deleted", True)
