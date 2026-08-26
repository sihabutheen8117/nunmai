from datetime import UTC, datetime, timedelta

from nunmai_api.artifact_retention_service import _audit_event
from nunmai_api.postgres_repository import PostgresRepository
from nunmai_contracts.artifact_retention import (
    ArtifactOrphanCandidate,
    ArtifactOrphanReason,
    ArtifactOrphanResolution,
    ArtifactOrphanResolutionOutcome,
)
from nunmai_contracts.governance import AuditAction
from nunmai_contracts.source_snapshot import contract_fingerprint
from tests.database.test_postgres_repository import (
    FakeConnection,
    FakeCursor,
    SequencedCursor,
)


NOW = datetime(2026, 8, 26, 10, 0, tzinfo=UTC)


def _repository(cursor: FakeCursor) -> PostgresRepository:
    connection = FakeConnection(cursor)
    return PostgresRepository("", connection_factory=lambda: connection)


def _candidate() -> ArtifactOrphanCandidate:
    return ArtifactOrphanCandidate(
        orphan_id="obj_11111111-1111-4111-8111-111111111111",
        organization_id="org_22222222-2222-4222-8222-222222222222",
        project_id="prj_33333333-3333-4333-8333-333333333333",
        artifact_uri=(
            "nunmai://tenants/org_22222222-2222-4222-8222-222222222222/"
            "projects/prj_33333333-3333-4333-8333-333333333333/labels.parquet"
        ),
        artifact_sha256="4" * 64,
        byte_size=123,
        reason=ArtifactOrphanReason.DELAYED_LABEL_PUBLICATION_RACE,
        source_resource_id="lbl_55555555-5555-4555-8555-555555555555",
        discovered_at=NOW,
        delete_after=NOW + timedelta(days=1),
        created_by="svc_00000000-0000-4000-8000-000000000003",
    )


def _registration_event(candidate: ArtifactOrphanCandidate):
    return _audit_event(
        event_id="aud_66666666-6666-4666-8666-666666666666",
        organization_id=candidate.organization_id,
        actor_id=candidate.created_by,
        action=AuditAction.ARTIFACT_ORPHAN_REGISTERED,
        resource_id=candidate.orphan_id,
        evidence_sha256=contract_fingerprint(candidate),
        occurred_at=NOW,
        correlation_id="corr-register-orphan",
        reason_code=candidate.reason.value,
        previous_event_id=None,
    )


def test_postgres_registers_candidate_and_audit_atomically() -> None:
    candidate = _candidate()
    cursor = SequencedCursor([[]])
    repository = _repository(cursor)

    assert repository.register_artifact_orphans(
        (candidate,), (_registration_event(candidate),)
    ) == (candidate,)

    statements = [item[0] for item in cursor.statements]
    assert "set_config" in statements[0]
    assert "SELECT candidate FROM artifact_orphan_candidates" in statements[1]
    assert "INSERT INTO artifact_orphan_candidates" in statements[2]
    assert "INSERT INTO audit_events" in statements[3]


def test_postgres_lists_only_unresolved_eligible_candidates_and_checks_explicit_uri() -> None:
    candidate = _candidate()
    list_cursor = FakeCursor(rows=[{"candidate": candidate.model_dump(mode="json")}])
    listed = _repository(list_cursor).list_eligible_artifact_orphans(
        candidate.organization_id,
        candidate.project_id,
        delete_before=NOW + timedelta(days=1),
        limit=20,
    )
    assert listed == [candidate]
    assert "resolution.orphan_id IS NULL" in list_cursor.statements[1][0]
    assert "candidate.delete_after <= %s" in list_cursor.statements[1][0]

    reference_cursor = FakeCursor(rows=[{"exists": 1}])
    assert _repository(reference_cursor).artifact_reference_exists(candidate) is True
    reference_sql = reference_cursor.statements[1][0]
    assert "manifest -> 'label_artifact' ->> 'uri' = %s" in reference_sql
    assert "manifest ->> 'manifest_uri' = %s" in reference_sql


def test_postgres_resolution_binds_candidate_fingerprint_and_audit() -> None:
    candidate = _candidate()
    resolution = ArtifactOrphanResolution(
        resolution_id="obj_77777777-7777-4777-8777-777777777777",
        orphan_id=candidate.orphan_id,
        organization_id=candidate.organization_id,
        project_id=candidate.project_id,
        candidate_sha256=contract_fingerprint(candidate),
        outcome=ArtifactOrphanResolutionOutcome.DELETED,
        artifact_deleted=True,
        resolved_at=NOW + timedelta(days=1),
        created_by=candidate.created_by,
    )
    event = _audit_event(
        event_id="aud_88888888-8888-4888-8888-888888888888",
        organization_id=candidate.organization_id,
        actor_id=candidate.created_by,
        action=AuditAction.ARTIFACT_ORPHAN_RESOLVED,
        resource_id=resolution.resolution_id,
        evidence_sha256=contract_fingerprint(resolution),
        occurred_at=resolution.resolved_at,
        correlation_id="corr-resolve-orphan",
        reason_code=resolution.outcome.value,
        previous_event_id=None,
    )
    cursor = SequencedCursor(
        [[{"candidate_sha256": contract_fingerprint(candidate)}], []]
    )

    assert _repository(cursor).resolve_artifact_orphan(resolution, event) == resolution
    statements = [item[0] for item in cursor.statements]
    assert "SELECT candidate_sha256 FROM artifact_orphan_candidates" in statements[1]
    assert "SELECT resolution FROM artifact_orphan_resolutions" in statements[2]
    assert "INSERT INTO artifact_orphan_resolutions" in statements[3]
    assert "INSERT INTO audit_events" in statements[4]
