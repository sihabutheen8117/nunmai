from datetime import timedelta
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as parquet
import pytest

from nunmai_adapters.artifacts import LocalArtifactStore
from nunmai_api.prediction_design_service import PredictionDesignPlanner
from nunmai_api.preparation_service import PreparationError, PreparedDatasetService
from nunmai_contracts.governance import ActorRole, ApprovalDecision, ApprovalDecisionKind
from nunmai_contracts.prediction_design import build_prediction_design_review
from nunmai_contracts.prepared_dataset import PreparedDatasetManifest, PreparedPartitionKind
from tests.domain.test_prediction_design import ACTOR_ID, evidence, request


REVIEWER_ID = "usr_44444444-4444-4444-8444-444444444444"


def approved_inputs(tmp_path: Path):
    snapshot_profile = evidence(tmp_path)
    proposal = PredictionDesignPlanner().propose(
        evidence=snapshot_profile,
        request=request(snapshot_profile.snapshot.dataset_version_id),
        requested_by=ACTOR_ID,
        correlation_id="corr-preparation",
        idempotency_key="prediction-design-preparation-0001",
    )
    decided_at = proposal.approval_request.requested_at + timedelta(seconds=1)
    decision = ApprovalDecision(
        decision_id="apd_55555555-5555-4555-8555-555555555555",
        approval_id=proposal.approval_request.approval_id,
        organization_id=proposal.organization_id,
        project_id=proposal.project_id,
        decision=ApprovalDecisionKind.APPROVE,
        decided_by=REVIEWER_ID,
        actor_roles=[ActorRole.ML_REVIEWER],
        decided_at=decided_at,
        rationale="The target and point-in-time feature choices are acceptable.",
        request_fingerprint=proposal.approval_request_sha256,
        correlation_id="corr-preparation",
    )
    review = build_prediction_design_review(proposal, [decision], decided_at)
    return snapshot_profile, proposal, review, decided_at


def test_approved_preparation_publishes_reproducible_numeric_partitions(
    tmp_path: Path,
) -> None:
    snapshot_profile, proposal, review, decided_at = approved_inputs(tmp_path)
    store = LocalArtifactStore(tmp_path)
    created_at = decided_at + timedelta(seconds=1)
    service = PreparedDatasetService(store, clock=lambda: created_at)

    first = service.execute(
        review=review,
        evidence=snapshot_profile,
        authorized_at=decided_at,
        idempotency_key="approved-preparation-0001",
    )
    second = service.execute(
        review=review,
        evidence=snapshot_profile,
        authorized_at=decided_at,
        idempotency_key="approved-preparation-0001",
    )

    assert second == first
    assert first.plan_id == proposal.plan.plan_id
    assert first.source_row_count == 30
    assert first.output_row_count == 28
    assert first.excluded_row_count == 2
    assert {partition.kind for partition in first.partitions} == set(
        PreparedPartitionKind
    )
    assert sum(item.positive_count for item in first.partitions) == 10
    assert [item.source_column for item in first.feature_lineage] == [
        "amount",
        "segment",
    ]
    assert len(first.feature_columns) == 3
    public_manifest = first.model_dump_json().encode()
    assert b'"smb"' not in public_manifest
    assert b'"enterprise"' not in public_manifest

    for partition in first.partitions:
        table = parquet.read_table(pa.BufferReader(store.read_bytes(partition.uri)))
        assert table.num_rows == partition.row_count
        assert table.column_names == [
            "customer_id",
            "as_of_date",
            "churned",
            *first.feature_columns,
        ]
        assert all(pa.types.is_floating(table.schema.field(name).type) for name in first.feature_columns)
        assert "cancellation_date" not in table.column_names
        assert "status_after_30d" not in table.column_names
    transformer = store.read_bytes(first.transformer.uri)
    assert b'"training_partition_only_fit":true' in transformer
    assert PreparedDatasetManifest.model_validate_json(
        store.read_bytes(first.manifest_uri)
    ) == first

    with pytest.raises(ValueError, match="not approved"):
        service.execute(
            review=review,
            evidence=snapshot_profile,
            authorized_at=proposal.approval_request.expires_at,
            idempotency_key="approved-preparation-0001",
        )

    store._path(first.partitions[0].uri).write_bytes(b"tampered")
    with pytest.raises(PreparationError, match="fingerprint_mismatch"):
        service.execute(
            review=review,
            evidence=snapshot_profile,
            authorized_at=decided_at,
            idempotency_key="approved-preparation-0001",
        )


def test_pending_design_cannot_prepare(tmp_path: Path) -> None:
    snapshot_profile, proposal, _, decided_at = approved_inputs(tmp_path)
    pending = build_prediction_design_review(proposal, [], decided_at)

    with pytest.raises(ValueError, match="not approved"):
        PreparedDatasetService(LocalArtifactStore(tmp_path)).execute(
            review=pending,
            evidence=snapshot_profile,
            authorized_at=decided_at,
            idempotency_key="pending-preparation-0001",
        )
