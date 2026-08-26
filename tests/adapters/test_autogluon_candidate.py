from io import BytesIO
from pathlib import Path
import zipfile

import numpy as np
import pytest

from nunmai_adapters.autogluon_candidate import (
    AutoGluonTabularTrainer,
    CandidateRuntimeError,
)
from nunmai_contracts.candidate import CandidateResourceBudget


class FakeFrame:
    def __init__(self, values, columns) -> None:
        self.values = np.asarray(values)
        self.columns = list(columns)
        self.assigned: dict[str, np.ndarray] = {}

    def __setitem__(self, key: str, value) -> None:
        self.assigned[key] = np.asarray(value)

    def __len__(self) -> int:
        return len(self.values)


class FakePandas:
    DataFrame = FakeFrame


class FakeProbabilityFrame:
    columns = [0, 1]

    def __init__(self, row_count: int) -> None:
        self.values = {
            0: np.full(row_count, 0.25),
            1: np.full(row_count, 0.75),
        }

    def __getitem__(self, key: int):
        return self.values[key]


class FakeLeaderboard:
    def to_dict(self, *, orient: str):
        assert orient == "records"
        return [
            {
                "model": "WeightedEnsemble_L2",
                "model_type": "WeightedEnsembleModel",
                "score_val": 0.95,
                "fit_time": 0.2,
                "pred_time_val": 0.01,
            },
            {
                "model": "LightGBM",
                "model_type": "LGBModel",
                "score_val": 0.9,
                "fit_time": 0.1,
                "pred_time_val": 0.005,
            },
        ]


class FakeImportance:
    def iterrows(self):
        return iter(
            [
                ("amount", {"importance": 0.8}),
                ("segment", {"importance": 0.2}),
            ]
        )


class FakePredictor:
    model_best = "WeightedEnsemble_L2"
    latest: "FakePredictor | None" = None

    def __init__(self, **kwargs) -> None:
        self.init_kwargs = kwargs
        self.fit_kwargs = None
        self.clone_model = None
        FakePredictor.latest = self

    def fit(self, **kwargs) -> None:
        self.fit_kwargs = kwargs
        root = Path(self.init_kwargs["path"])
        root.mkdir(parents=True, exist_ok=True)
        (root / "training-cache.bin").write_bytes(b"must-not-be-in-deployment-zip")

    def leaderboard(self, **kwargs):
        assert kwargs == {"extra_info": True, "silent": True}
        return FakeLeaderboard()

    def feature_importance(self, frame, **kwargs):
        assert "__nunmai_target__" in frame.assigned
        assert kwargs["model"] == self.model_best
        return FakeImportance()

    def predict_proba(self, frame, **kwargs):
        assert "__nunmai_target__" not in frame.assigned
        assert kwargs["model"] == self.model_best
        return FakeProbabilityFrame(len(frame))

    def clone_for_deployment(self, *, path: str, model: str) -> None:
        self.clone_model = model
        root = Path(path)
        root.mkdir(parents=True, exist_ok=True)
        (root / "model.bin").write_bytes(b"deployment-model")


class FakeTabular:
    TabularPredictor = FakePredictor


def test_real_adapter_passes_governed_budget_seed_and_exports_deployment_clone(
    monkeypatch,
) -> None:
    trainer = AutoGluonTabularTrainer()
    monkeypatch.setattr(trainer, "_require_compatible_python", lambda: None)
    monkeypatch.setattr(
        trainer,
        "_load_runtime",
        lambda: (FakePandas, FakeTabular, "1.6.1"),
    )
    budget = CandidateResourceBudget(
        time_limit_seconds=120,
        cpu_count=2,
        memory_limit_gb=3,
        gpu_count=0,
        candidate_limit=3,
        max_estimated_cost_usd=5,
        cpu_hour_cost_usd=0.05,
        gpu_hour_cost_usd=1,
    )

    fitted = trainer.fit_select(
        feature_names=["amount", "segment"],
        train_features=np.asarray([[1.0, 0.0], [2.0, 1.0]]),
        train_target=np.asarray([0.0, 1.0]),
        validation_features=np.asarray([[3.0, 0.0], [4.0, 1.0]]),
        validation_target=np.asarray([0.0, 1.0]),
        random_seed=271828,
        budget=budget,
        allowed_model_types=["GBM", "CAT"],
    )
    predictor = FakePredictor.latest
    assert predictor is not None and predictor.fit_kwargs is not None
    fit = predictor.fit_kwargs
    assert fit["time_limit"] == 120
    assert fit["num_cpus"] == 2
    assert fit["num_gpus"] == 0
    assert fit["memory_limit"] == 3
    assert fit["num_bag_folds"] == 0
    assert fit["num_stack_levels"] == 0
    assert fit["dynamic_stacking"] is False
    assert fit["hyperparameters"] == {
        "GBM": {"seed": 271828},
        "CAT": {"random_seed": 271828},
    }
    assert fit["train_data"] is not fit["tuning_data"]
    assert "__nunmai_target__" in fit["train_data"].assigned
    assert "__nunmai_target__" in fit["tuning_data"].assigned
    assert np.allclose(
        fitted.predict_positive(np.asarray([[5.0, 0.0], [6.0, 1.0]])),
        [0.75, 0.75],
    )
    bundle = fitted.export_model_bundle()
    with zipfile.ZipFile(BytesIO(bundle)) as archive:
        assert archive.namelist() == ["model.bin"]
        assert archive.read("model.bin") == b"deployment-model"
    assert predictor.clone_model == "WeightedEnsemble_L2"
    fitted.close()


def test_real_adapter_rejects_an_unreviewed_autogluon_version(monkeypatch) -> None:
    trainer = AutoGluonTabularTrainer()
    monkeypatch.setattr(trainer, "_require_compatible_python", lambda: None)
    monkeypatch.setattr(
        trainer,
        "_load_runtime",
        lambda: (FakePandas, FakeTabular, "1.6.2"),
    )
    budget = CandidateResourceBudget(
        time_limit_seconds=120,
        cpu_count=2,
        memory_limit_gb=3,
        gpu_count=0,
        candidate_limit=2,
        max_estimated_cost_usd=5,
        cpu_hour_cost_usd=0.05,
        gpu_hour_cost_usd=1,
    )

    with pytest.raises(CandidateRuntimeError, match="autogluon_version_mismatch"):
        trainer.fit_select(
            feature_names=["amount"],
            train_features=np.asarray([[1.0], [2.0]]),
            train_target=np.asarray([0.0, 1.0]),
            validation_features=np.asarray([[3.0], [4.0]]),
            validation_target=np.asarray([0.0, 1.0]),
            random_seed=1,
            budget=budget,
            allowed_model_types=["GBM"],
        )
