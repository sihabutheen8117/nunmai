import json
from datetime import timedelta
from pathlib import Path

import pytest

from nunmai_adapters.artifacts import LocalArtifactStore
from nunmai_api import baseline_service as baseline_module
from nunmai_api.baseline_service import BaselineTrainingError, LogisticBaselineService
from nunmai_api.preparation_service import PreparedDatasetService
from nunmai_contracts.baseline import BaselineExperimentManifest
from nunmai_contracts.prediction_design import build_prediction_design_review
from nunmai_contracts.prepared_dataset import PreparedPartitionKind
from tests.domain.test_preparation import approved_inputs


def baseline_inputs(tmp_path: Path):
    snapshot_profile, proposal, review, decided_at = approved_inputs(tmp_path)
    store = LocalArtifactStore(tmp_path)
    prepared = PreparedDatasetService(
        store,
        clock=lambda: decided_at + timedelta(seconds=1),
    ).execute(
        review=review,
        evidence=snapshot_profile,
        authorized_at=decided_at,
        idempotency_key="baseline-preparation-0001",
    )
    return store, proposal, review, prepared, decided_at


def test_logistic_baseline_is_retained_reproducible_and_test_is_evaluated_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, proposal, review, prepared, decided_at = baseline_inputs(tmp_path)
    service = LogisticBaselineService(
        store,
        clock=lambda: decided_at + timedelta(seconds=2),
    )

    first = service.execute(
        review=review,
        prepared=prepared,
        authorized_at=decided_at,
    )
    def unexpected_partition_evaluation(*args: object, **kwargs: object) -> None:
        del args, kwargs
        raise AssertionError("an exact retry must not evaluate prepared partitions")

    monkeypatch.setattr(
        baseline_module,
        "_read_partition",
        unexpected_partition_evaluation,
    )
    second = service.execute(
        review=review,
        prepared=prepared,
        authorized_at=decided_at,
    )

    assert second == first
    assert first.plan_id == proposal.plan.plan_id
    assert first.model_state == "registered"
    assert first.test_evaluated_once is True
    assert first.selected_threshold == next(
        item.threshold
        for item in first.metrics
        if item.partition == PreparedPartitionKind.VALIDATION
    )
    assert {item.partition for item in first.metrics} == set(PreparedPartitionKind)
    assert all(0 <= item.roc_auc <= 1 for item in first.metrics)
    assert all(0 <= item.pr_auc <= 1 for item in first.metrics)
    assert all(item.row_count > 0 for item in first.metrics)

    model = json.loads(store.read_bytes(first.model_artifact.uri))
    assert model["feature_columns"] == prepared.feature_columns
    assert len(model["coefficients"]) == len(prepared.feature_columns)
    assert len(model["standardization_means"]) == len(prepared.feature_columns)
    assert b"customer_id" not in store.read_bytes(first.model_artifact.uri)
    assert BaselineExperimentManifest.model_validate_json(
        store.read_bytes(first.manifest_uri)
    ) == first

    store._path(first.metrics_artifact.uri).write_bytes(b"tampered")
    with pytest.raises(BaselineTrainingError, match="fingerprint_mismatch"):
        service.execute(
            review=review,
            prepared=prepared,
            authorized_at=decided_at,
        )


def test_pending_or_expired_design_cannot_train_baseline(tmp_path: Path) -> None:
    store, proposal, approved, prepared, decided_at = baseline_inputs(tmp_path)
    pending = build_prediction_design_review(proposal, [], decided_at)
    service = LogisticBaselineService(store)

    with pytest.raises(ValueError, match="not approved"):
        service.execute(
            review=pending,
            prepared=prepared,
            authorized_at=decided_at,
        )
    with pytest.raises(ValueError, match="not approved"):
        service.execute(
            review=approved,
            prepared=prepared,
            authorized_at=proposal.approval_request.expires_at,
        )


def test_authoritative_retained_record_blocks_retraining_when_manifest_is_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, _, review, prepared, decided_at = baseline_inputs(tmp_path)
    service = LogisticBaselineService(store)
    retained = service.execute(
        review=review,
        prepared=prepared,
        authorized_at=decided_at,
    )
    store._path(retained.manifest_uri).unlink()

    def unexpected_partition_evaluation(*args: object, **kwargs: object) -> None:
        del args, kwargs
        raise AssertionError("retained evidence loss must not trigger retraining")

    monkeypatch.setattr(
        baseline_module,
        "_read_partition",
        unexpected_partition_evaluation,
    )
    with pytest.raises(BaselineTrainingError, match="retained_baseline_manifest_missing"):
        service.execute(
            review=review,
            prepared=prepared,
            authorized_at=decided_at,
            retained=retained,
        )
