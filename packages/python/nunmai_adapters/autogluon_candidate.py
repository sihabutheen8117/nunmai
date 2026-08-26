"""Optional AutoGluon worker adapter for governed tabular candidates."""

from dataclasses import dataclass
from io import BytesIO
import importlib
from importlib import metadata
from pathlib import Path
import shutil
import sys
import tempfile
import time
from typing import Protocol, runtime_checkable
import zipfile

import numpy as np

from nunmai_contracts.candidate import CandidateResourceBudget


class CandidateRuntimeError(RuntimeError):
    """Safe, machine-readable failure at the heavyweight worker boundary."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class RuntimeLeaderboardEntry:
    model_name: str
    model_type: str
    validation_score: float
    fit_time_seconds: float
    validation_prediction_time_seconds: float


@runtime_checkable
class FittedCandidate(Protocol):
    engine_version: str
    selected_model_name: str
    selected_model_type: str
    training_duration_seconds: float
    validation_inference_latency_ms_per_row: float
    leaderboard: list[RuntimeLeaderboardEntry]
    feature_importance: list[tuple[str, float]]

    def predict_positive(self, features: np.ndarray) -> np.ndarray: ...

    def export_model_bundle(self) -> bytes: ...

    def close(self) -> None: ...


@runtime_checkable
class CandidateTrainer(Protocol):
    engine_name: str

    def fit_select(
        self,
        *,
        feature_names: list[str],
        train_features: np.ndarray,
        train_target: np.ndarray,
        validation_features: np.ndarray,
        validation_target: np.ndarray,
        random_seed: int,
        budget: CandidateResourceBudget,
        allowed_model_types: list[str],
    ) -> FittedCandidate: ...


def _positive_probabilities(value: object, row_count: int) -> np.ndarray:
    try:
        columns = getattr(value, "columns", None)
        if columns is not None:
            selected = 1 if 1 in columns else columns[-1]
            array = np.asarray(value[selected], dtype=np.float64)
        else:
            array = np.asarray(value, dtype=np.float64)
    except (IndexError, KeyError, TypeError, ValueError) as exc:
        raise CandidateRuntimeError("autogluon_probability_shape_invalid") from exc
    array = array.reshape(-1)
    if (
        len(array) != row_count
        or not np.all(np.isfinite(array))
        or np.any(array < 0)
        or np.any(array > 1)
    ):
        raise CandidateRuntimeError("autogluon_probability_values_invalid")
    return array


def _deterministic_zip(root: Path) -> bytes:
    output = BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(item for item in root.rglob("*") if item.is_file()):
            relative = path.relative_to(root).as_posix()
            info = zipfile.ZipInfo(relative, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            archive.writestr(info, path.read_bytes())
    content = output.getvalue()
    if not content:
        raise CandidateRuntimeError("autogluon_model_bundle_empty")
    return content


class _AutoGluonFittedCandidate(FittedCandidate):
    def __init__(
        self,
        *,
        predictor: object,
        pandas_module: object,
        feature_names: list[str],
        model_root: Path,
        temporary_root: Path,
        engine_version: str,
        selected_model_name: str,
        selected_model_type: str,
        training_duration_seconds: float,
        validation_inference_latency_ms_per_row: float,
        leaderboard: list[RuntimeLeaderboardEntry],
        feature_importance: list[tuple[str, float]],
    ) -> None:
        self.predictor = predictor
        self.pandas = pandas_module
        self.feature_names = feature_names
        self.model_root = model_root
        self.temporary_root = temporary_root
        self.engine_version = engine_version
        self.selected_model_name = selected_model_name
        self.selected_model_type = selected_model_type
        self.training_duration_seconds = training_duration_seconds
        self.validation_inference_latency_ms_per_row = (
            validation_inference_latency_ms_per_row
        )
        self.leaderboard = leaderboard
        self.feature_importance = feature_importance
        self._model_bundle: bytes | None = None

    def predict_positive(self, features: np.ndarray) -> np.ndarray:
        if features.ndim != 2 or features.shape[1] != len(self.feature_names):
            raise CandidateRuntimeError("candidate_feature_shape_invalid")
        frame = self.pandas.DataFrame(features, columns=self.feature_names)
        try:
            probabilities = self.predictor.predict_proba(
                frame,
                model=self.selected_model_name,
                as_multiclass=True,
            )
        except Exception as exc:  # AutoGluon model families expose varied failures.
            raise CandidateRuntimeError("autogluon_prediction_failed") from exc
        return _positive_probabilities(probabilities, len(features))

    def export_model_bundle(self) -> bytes:
        if self._model_bundle is not None:
            return self._model_bundle
        deployment_root = self.temporary_root / "deployment"
        try:
            self.predictor.clone_for_deployment(
                path=str(deployment_root),
                model=self.selected_model_name,
            )
            self._model_bundle = _deterministic_zip(deployment_root)
        except Exception as exc:
            raise CandidateRuntimeError("autogluon_deployment_clone_failed") from exc
        return self._model_bundle

    def close(self) -> None:
        shutil.rmtree(self.temporary_root, ignore_errors=True)


class AutoGluonTabularTrainer(CandidateTrainer):
    """Load AutoGluon only inside a compatible candidate worker process."""

    engine_name = "autogluon_tabular"
    supported_engine_version = "1.6.1"
    seed_parameter_by_model_type = {
        "GBM": "seed",
        "CAT": "random_seed",
        "XGB": "seed",
    }

    @staticmethod
    def _require_compatible_python() -> None:
        if sys.version_info < (3, 10) or sys.version_info >= (3, 14):
            raise CandidateRuntimeError("autogluon_unsupported_python")

    @staticmethod
    def _load_runtime() -> tuple[object, object, str]:
        try:
            pandas = importlib.import_module("pandas")
            tabular = importlib.import_module("autogluon.tabular")
            engine_version = metadata.version("autogluon.tabular")
        except (ImportError, metadata.PackageNotFoundError) as exc:
            raise CandidateRuntimeError("autogluon_runtime_unavailable") from exc
        return pandas, tabular, engine_version

    def fit_select(
        self,
        *,
        feature_names: list[str],
        train_features: np.ndarray,
        train_target: np.ndarray,
        validation_features: np.ndarray,
        validation_target: np.ndarray,
        random_seed: int,
        budget: CandidateResourceBudget,
        allowed_model_types: list[str],
    ) -> FittedCandidate:
        self._require_compatible_python()
        if not allowed_model_types or len(allowed_model_types) + 1 > budget.candidate_limit:
            raise CandidateRuntimeError("autogluon_candidate_limit_invalid")
        if any(
            name not in self.seed_parameter_by_model_type
            for name in allowed_model_types
        ):
            raise CandidateRuntimeError("autogluon_model_type_not_allowed")
        pandas, tabular, engine_version = self._load_runtime()
        if engine_version != self.supported_engine_version:
            raise CandidateRuntimeError("autogluon_version_mismatch")

        temporary_root = Path(tempfile.mkdtemp(prefix="nunmai-autogluon-"))
        model_root = temporary_root / "predictor"
        train_frame = pandas.DataFrame(train_features, columns=feature_names)
        train_frame["__nunmai_target__"] = train_target.astype(np.int8)
        validation_frame = pandas.DataFrame(validation_features, columns=feature_names)
        validation_frame["__nunmai_target__"] = validation_target.astype(np.int8)
        try:
            predictor = tabular.TabularPredictor(
                label="__nunmai_target__",
                problem_type="binary",
                eval_metric="roc_auc",
                path=str(model_root),
                verbosity=0,
            )
            started_at = time.perf_counter()
            predictor.fit(
                train_data=train_frame,
                tuning_data=validation_frame,
                time_limit=budget.time_limit_seconds,
                hyperparameters={
                    name: {self.seed_parameter_by_model_type[name]: random_seed}
                    for name in allowed_model_types
                },
                fit_weighted_ensemble=True,
                dynamic_stacking=False,
                calibrate_decision_threshold=False,
                num_cpus=budget.cpu_count,
                num_gpus=budget.gpu_count,
                fit_strategy=budget.fit_strategy,
                memory_limit=budget.memory_limit_gb,
                num_bag_folds=0,
                num_stack_levels=0,
                raise_on_no_models_fitted=True,
            )
            training_duration = time.perf_counter() - started_at
            selected_model_name = str(predictor.model_best)
            leaderboard_frame = predictor.leaderboard(extra_info=True, silent=True)
            leaderboard: list[RuntimeLeaderboardEntry] = []
            for row in leaderboard_frame.to_dict(orient="records"):
                name = str(row["model"])
                model_type = str(row.get("model_type") or name.split("_")[0])
                leaderboard.append(
                    RuntimeLeaderboardEntry(
                        model_name=name,
                        model_type=model_type,
                        validation_score=float(row["score_val"]),
                        fit_time_seconds=max(0.0, float(row.get("fit_time") or 0.0)),
                        validation_prediction_time_seconds=max(
                            0.0,
                            float(row.get("pred_time_val") or 0.0),
                        ),
                    )
                )
            if not leaderboard or len(leaderboard) > budget.candidate_limit:
                raise CandidateRuntimeError("autogluon_candidate_limit_exceeded")
            selected_row = next(
                item for item in leaderboard if item.model_name == selected_model_name
            )
            importances_frame = predictor.feature_importance(
                validation_frame,
                model=selected_model_name,
                silent=True,
            )
            feature_importance = [
                (str(feature), float(row["importance"]))
                for feature, row in importances_frame.iterrows()
            ]
            if not feature_importance:
                raise CandidateRuntimeError("autogluon_explanations_unavailable")
            selected_model_type = selected_row.model_type
            latency = (
                selected_row.validation_prediction_time_seconds
                / len(validation_features)
                * 1000.0
            )
            return _AutoGluonFittedCandidate(
                predictor=predictor,
                pandas_module=pandas,
                feature_names=feature_names,
                model_root=model_root,
                temporary_root=temporary_root,
                engine_version=engine_version,
                selected_model_name=selected_model_name,
                selected_model_type=selected_model_type,
                training_duration_seconds=training_duration,
                validation_inference_latency_ms_per_row=latency,
                leaderboard=leaderboard,
                feature_importance=feature_importance,
            )
        except CandidateRuntimeError:
            shutil.rmtree(temporary_root, ignore_errors=True)
            raise
        except (KeyError, StopIteration, TypeError, ValueError) as exc:
            shutil.rmtree(temporary_root, ignore_errors=True)
            raise CandidateRuntimeError("autogluon_evidence_invalid") from exc
        except Exception as exc:  # Keep third-party messages out of the API boundary.
            shutil.rmtree(temporary_root, ignore_errors=True)
            raise CandidateRuntimeError("autogluon_training_failed") from exc
