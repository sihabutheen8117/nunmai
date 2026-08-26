from datetime import UTC, datetime, timedelta
import hashlib
import json

from nunmai_adapters.artifacts import ArtifactDeleteOutcome, LocalArtifactStore
from nunmai_api.artifact_retention_service import (
    ArtifactOrphanSweeper,
    ArtifactRetentionService,
)
from nunmai_api.repository import InMemoryRepository
from nunmai_contracts.identifiers import idempotent_id
from nunmai_contracts.monitoring import (
    DelayedLabelBatchManifest,
    LabelCoverage,
    MonitoringArtifact,
    monitoring_artifact_prefix,
)


ORGANIZATION_ID = "org_11111111-1111-4111-8111-111111111111"
PROJECT_ID = "prj_22222222-2222-4222-8222-222222222222"
DEPLOYMENT_ID = "dep_33333333-3333-4333-8333-333333333333"
LABEL_BATCH_ID = "lbl_44444444-4444-4444-8444-444444444444"
DISCOVERED_AT = datetime(2026, 8, 26, 10, 0, tzinfo=UTC)


def _failed_publication(store: LocalArtifactStore) -> DelayedLabelBatchManifest:
    label_bytes = b"synthetic-parquet-label-evidence"
    prefix = monitoring_artifact_prefix(
        ORGANIZATION_ID,
        PROJECT_ID,
        DEPLOYMENT_ID,
    )
    label_uri = f"{prefix}labels/{LABEL_BATCH_ID}/labels.parquet"
    manifest_uri = f"{prefix}labels/{LABEL_BATCH_ID}/manifest.json"
    stored = store.put_immutable(label_uri, label_bytes)
    manifest = DelayedLabelBatchManifest(
        label_batch_id=LABEL_BATCH_ID,
        organization_id=ORGANIZATION_ID,
        project_id=PROJECT_ID,
        batch_job_id="run_55555555-5555-4555-8555-555555555555",
        deployment_id=DEPLOYMENT_ID,
        model_version_id="mdl_66666666-6666-4666-8666-666666666666",
        plan_id="pln_77777777-7777-4777-8777-777777777777",
        package_manifest_sha256="1" * 64,
        prediction_manifest_sha256="2" * 64,
        prediction_output_sha256="3" * 64,
        label_artifact=MonitoringArtifact(
            uri=stored.uri,
            media_type="application/vnd.apache.parquet",
            byte_size=stored.byte_size,
            sha256=stored.sha256,
        ),
        manifest_uri=manifest_uri,
        row_count=1,
        positive_count=1,
        negative_count=0,
        coverage=LabelCoverage(prediction_count=2, labeled_count=1, coverage=0.5),
        cumulative_coverage=LabelCoverage(
            prediction_count=2,
            labeled_count=1,
            coverage=0.5,
        ),
        earliest_observed_at=DISCOVERED_AT - timedelta(days=1),
        latest_observed_at=DISCOVERED_AT - timedelta(days=1),
        received_at=DISCOVERED_AT,
        requested_by="usr_88888888-8888-4888-8888-888888888888",
        created_by="svc_00000000-0000-4000-8000-000000000003",
        correlation_id="corr-artifact-race",
        idempotency_key="delayed-label-race-0001",
    )
    store.put_immutable(
        manifest_uri,
        (
            json.dumps(
                manifest.model_dump(mode="json"),
                sort_keys=True,
                separators=(",", ":"),
            )
            + "\n"
        ).encode(),
    )
    return manifest


def test_failed_label_publication_is_retained_then_exactly_swept(tmp_path) -> None:
    store = LocalArtifactStore(tmp_path)
    repository = InMemoryRepository()
    manifest = _failed_publication(store)
    candidates = ArtifactRetentionService(
        store,
        clock=lambda: DISCOVERED_AT,
    ).register_delayed_label_publication_race(
        repository=repository,
        manifest=manifest,
        correlation_id="corr-artifact-race",
        previous_event_id=None,
    )

    assert len(candidates) == 2
    assert all(store.exists(item.artifact_uri) for item in candidates)
    too_early = ArtifactOrphanSweeper(
        repository,
        store,
        clock=lambda: DISCOVERED_AT + timedelta(hours=23, minutes=59),
    ).sweep(
        organization_id=ORGANIZATION_ID,
        project_id=PROJECT_ID,
        correlation_id="corr-sweep-too-early",
    )
    assert too_early.candidate_count == 0

    swept = ArtifactOrphanSweeper(
        repository,
        store,
        clock=lambda: DISCOVERED_AT + timedelta(hours=24),
    ).sweep(
        organization_id=ORGANIZATION_ID,
        project_id=PROJECT_ID,
        correlation_id="corr-sweep",
    )
    assert swept.deleted_count == 2
    assert swept.candidate_count == 2
    assert all(not store.exists(item.artifact_uri) for item in candidates)
    assert ArtifactOrphanSweeper(
        repository,
        store,
        clock=lambda: DISCOVERED_AT + timedelta(days=2),
    ).sweep(
        organization_id=ORGANIZATION_ID,
        project_id=PROJECT_ID,
        correlation_id="corr-sweep-retry",
    ).candidate_count == 0


def test_explicit_reference_and_fingerprint_mismatch_never_delete(tmp_path) -> None:
    store = LocalArtifactStore(tmp_path)
    repository = InMemoryRepository()
    manifest = _failed_publication(store)
    candidates = ArtifactRetentionService(
        store,
        clock=lambda: DISCOVERED_AT,
    ).register_delayed_label_publication_race(
        repository=repository,
        manifest=manifest,
        correlation_id="corr-artifact-race",
        previous_event_id=None,
    )
    referenced_uri = candidates[0].artifact_uri
    repository.artifact_reference_exists = lambda candidate: (  # type: ignore[method-assign]
        candidate.artifact_uri == referenced_uri
    )
    changed_path = store._path(candidates[1].artifact_uri)
    changed_path.write_bytes(b"unexpected-content")

    report = ArtifactOrphanSweeper(
        repository,
        store,
        clock=lambda: DISCOVERED_AT + timedelta(days=1),
    ).sweep(
        organization_id=ORGANIZATION_ID,
        project_id=PROJECT_ID,
        correlation_id="corr-safe-sweep",
    )

    assert report.retained_reference_count == 1
    assert report.fingerprint_mismatch_count == 1
    assert store.exists(referenced_uri)
    assert changed_path.read_bytes() == b"unexpected-content"
    assert store.delete_if_match(
        candidates[1].artifact_uri,
        hashlib.sha256(b"different").hexdigest(),
    ) == ArtifactDeleteOutcome.FINGERPRINT_MISMATCH
