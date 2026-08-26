from datetime import timedelta
from io import BytesIO
from pathlib import Path
import zipfile

import numpy as np
import pytest
from pydantic import ValidationError

from nunmai_adapters.autogluon_candidate import (
    AutoGluonTabularTrainer,
    CandidateRuntimeError,
    RuntimeLeaderboardEntry,
)
from nunmai_api import candidate_service as candidate_module
from nunmai_api.baseline_service import LogisticBaselineService
from nunmai_api.candidate_service import AutoGluonCandidateService
from nunmai_contracts.candidate import CandidateRecommendation, CandidateResourceBudget
from nunmai_contracts.governance import ApprovalKind, ModelVersionState
from nunmai_contracts.prepared_dataset import PreparedPartitionKind
from tests.domain.test_baseline import baseline_inputs


class FakeFittedCandidate:
    engine_version = "1.6.1-test"
    selected_model_name = "WeightedEnsemble_L2"
    selected_model_type = "WeightedEnsembleModel"
    training_duration_seconds = 3.25
    validation_inference_latency_ms_per_row = 0.4
    leaderboard = [
        RuntimeLeaderboardEntry(
            model_name="WeightedEnsemble_L2",
            model_type="WeightedEnsembleModel",
            validation_score=1.0,
            fit_time_seconds=3.25,
            validation_prediction_time_seconds=0.002,
        ),
        RuntimeLeaderboardEntry(
            model_name="LightGBM",
            model_type="LGBModel",
            validation_score=0.95,
            fit_time_seconds=2.5,
            validation_prediction_time_seconds=0.001,
        ),
    ]

    def __init__(
        self,
        feature_names: list[str],
        train_features: np.ndarray,
        train_target: np.ndarray,
    ) -> None:
        self.feature_importance = [(feature_names[0], 1.0)] + [
            (name, 0.0) for name in feature_names[1:]
        ]
        positive_values = np.sort(np.unique(train_features[train_target == 1.0, 0]))
        self.positive_origin = float(positive_values[0])
        self.positive_period = float(np.min(np.diff(positive_values)))
        self.closed = False

    def predict_positive(self, features: np.ndarray) -> np.ndarray:
        offsets = (features[:, 0] - self.positive_origin) / self.positive_period
        is_positive = np.isclose(offsets, np.rint(offsets), atol=1e-8)
        return np.where(is_positive, 0.99, 0.01)

    def export_model_bundle(self) -> bytes:
        output = BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            archive.writestr("predictor/model.txt", "fake-autogluon-model")
        return output.getvalue()

    def close(self) -> None:
        self.closed = True


class FakeCandidateTrainer:
    engine_name = "autogluon_tabular"

    def __init__(self) -> None:
        self.calls = 0
        self.last_session: FakeFittedCandidate | None = None

    def fit_select(self, **kwargs):
        self.calls += 1
        assert "test_features" not in kwargs
        assert "test_target" not in kwargs
        assert kwargs["budget"].time_limit_seconds == 3600
        self.last_session = FakeFittedCandidate(
            kwargs["feature_names"],
            kwargs["train_features"],
            kwargs["train_target"],
        )
        return self.last_session


class SlowFakeCandidateTrainer(FakeCandidateTrainer):
    def fit_select(self, **kwargs):
        session = super().fit_select(**kwargs)
        session.validation_inference_latency_ms_per_row = 100_000.0
        return session


def test_candidate_uses_validation_for_selection_and_evaluates_test_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, _, review, prepared, decided_at = baseline_inputs(tmp_path)
    baseline = LogisticBaselineService(
        store,
        clock=lambda: decided_at + timedelta(seconds=2),
    ).execute(
        review=review,
        prepared=prepared,
        authorized_at=decided_at,
    )
    trainer = FakeCandidateTrainer()
    service = AutoGluonCandidateService(
        store,
        trainer,
        clock=lambda: decided_at + timedelta(seconds=3),
    )

    first = service.execute(
        review=review,
        prepared=prepared,
        baseline=baseline,
        authorized_at=decided_at,
        correlation_id="corr-candidate",
    )

    def unexpected_partition_read(*args: object, **kwargs: object) -> None:
        del args, kwargs
        raise AssertionError("an exact retry must not inspect prepared partitions")

    monkeypatch.setattr(candidate_module, "_read_partition", unexpected_partition_read)
    second = service.execute(
        review=review,
        prepared=prepared,
        baseline=baseline,
        authorized_at=decided_at,
        correlation_id="corr-candidate",
    )

    assert second == first
    assert trainer.calls == 1
    assert trainer.last_session is not None and trainer.last_session.closed
    assert first.selection_used_test_data is False
    assert first.test_evaluated_once is True
    assert first.recommendation == CandidateRecommendation.NOMINATE
    assert first.model_state == ModelVersionState.CANDIDATE
    assert first.approval_request is not None
    assert first.approval_request.kind == ApprovalKind.CANDIDATE_ACCEPTANCE
    assert first.approval_request.subject.resource_id == first.model_version_id
    assert {item.partition for item in first.metrics} == set(PreparedPartitionKind)
    assert all(item.passed for item in first.baseline_comparisons)
    assert first.resource_usage.budget_adhered is True
    assert first.resource_usage.cost_budget_adhered is True
    assert first.resource_usage.estimated_cost_usd > 0
    assert first.model_artifact.media_type == "application/zip"
    assert store.read_bytes(first.model_card_artifact.uri).startswith(
        b"# Nunmai Candidate Model Card"
    )

    tampered = first.model_dump(mode="python")
    tampered["approval_request_sha256"] = "f" * 64
    with pytest.raises(ValidationError, match="not bound to the model"):
        type(first).model_validate(tampered)


def test_candidate_that_fails_a_gate_is_retained_without_acceptance_request(
    tmp_path: Path,
) -> None:
    store, _, review, prepared, decided_at = baseline_inputs(tmp_path)
    baseline = LogisticBaselineService(store).execute(
        review=review,
        prepared=prepared,
        authorized_at=decided_at,
    )

    manifest = AutoGluonCandidateService(
        store,
        SlowFakeCandidateTrainer(),
        max_estimated_cost_usd=0.000001,
    ).execute(
        review=review,
        prepared=prepared,
        baseline=baseline,
        authorized_at=decided_at,
        correlation_id="corr-candidate-no-go",
    )

    assert manifest.recommendation == CandidateRecommendation.NO_GO
    assert manifest.model_state == ModelVersionState.REGISTERED
    assert manifest.approval_request is None
    assert manifest.approval_request_sha256 is None
    assert "inference_latency_limit_exceeded" in manifest.recommendation_reasons
    assert "estimated_cost_budget_exceeded" in manifest.recommendation_reasons


def test_real_adapter_fails_safely_when_worker_runtime_is_unavailable() -> None:
    budget = CandidateResourceBudget(
        time_limit_seconds=60,
        cpu_count=1,
        memory_limit_gb=1,
        gpu_count=0,
        candidate_limit=2,
        max_estimated_cost_usd=5,
        cpu_hour_cost_usd=0.05,
        gpu_hour_cost_usd=1,
    )
    with pytest.raises(CandidateRuntimeError) as caught:
        AutoGluonTabularTrainer().fit_select(
            feature_names=["feature"],
            train_features=np.asarray([[0.0], [1.0], [2.0], [3.0]]),
            train_target=np.asarray([0.0, 1.0, 0.0, 1.0]),
            validation_features=np.asarray([[4.0], [5.0]]),
            validation_target=np.asarray([0.0, 1.0]),
            random_seed=7,
            budget=budget,
            allowed_model_types=["GBM"],
        )
    assert caught.value.code in {
        "autogluon_unsupported_python",
        "autogluon_runtime_unavailable",
    }
