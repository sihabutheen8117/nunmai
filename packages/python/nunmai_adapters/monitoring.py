"""Monitoring-engine boundary and optional Evidently implementation."""

from dataclasses import dataclass
import json
from typing import Protocol, runtime_checkable

import numpy as np


class MonitoringEngineError(RuntimeError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class MonitoringEngineResult:
    engine: str
    engine_version: str
    snapshot_json: bytes


@runtime_checkable
class MonitoringEngine(Protocol):
    def run(
        self,
        *,
        reference_features: np.ndarray,
        current_features: np.ndarray,
        feature_columns: list[str],
        labels: np.ndarray,
        probabilities: np.ndarray,
        predicted_labels: np.ndarray,
        threshold: float,
    ) -> MonitoringEngineResult: ...


class EvidentlyMonitoringEngine(MonitoringEngine):
    """Produce native Evidently 0.7 snapshots without leaking row data to metadata."""

    def run(
        self,
        *,
        reference_features: np.ndarray,
        current_features: np.ndarray,
        feature_columns: list[str],
        labels: np.ndarray,
        probabilities: np.ndarray,
        predicted_labels: np.ndarray,
        threshold: float,
    ) -> MonitoringEngineResult:
        try:
            import evidently
            import pandas as pd
            from evidently import (
                BinaryClassification,
                DataDefinition,
                Dataset,
                Report,
            )
            from evidently.presets import ClassificationPreset, DataDriftPreset
        except ImportError as exc:
            raise MonitoringEngineError("evidently_runtime_unavailable") from exc

        try:
            reference = pd.DataFrame(reference_features, columns=feature_columns)
            current = pd.DataFrame(current_features, columns=feature_columns)
            drift = Report(
                [DataDriftPreset(method="psi", threshold=0.2, drift_share=0.5)]
            ).run(current, reference)

            performance_frame = pd.DataFrame(
                {
                    "target": labels.astype(int),
                    "prediction": predicted_labels.astype(int),
                    "probability": probabilities.astype(float),
                }
            )
            definition = DataDefinition(
                categorical_columns=["target", "prediction"],
                numerical_columns=["probability"],
                classification=[
                    BinaryClassification(
                        target="target",
                        prediction_labels="prediction",
                        prediction_probas="probability",
                        pos_label=1,
                    )
                ],
            )
            performance = Report(
                [ClassificationPreset(probas_threshold=threshold)]
            ).run(
                Dataset.from_pandas(
                    performance_frame,
                    data_definition=definition,
                ),
                None,
            )
            payload = {
                "schema_version": "1.0.0",
                "engine": "evidently",
                "engine_version": evidently.__version__,
                "data_drift": drift.dict(),
                "classification_performance": performance.dict(),
            }
            encoded = (
                json.dumps(
                    payload,
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=True,
                    allow_nan=False,
                )
                + "\n"
            ).encode("utf-8")
        except Exception as exc:
            raise MonitoringEngineError("evidently_report_failed") from exc
        return MonitoringEngineResult(
            engine="evidently",
            engine_version=evidently.__version__,
            snapshot_json=encoded,
        )
