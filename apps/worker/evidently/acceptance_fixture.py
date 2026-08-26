"""Bounded real-engine acceptance fixture for the isolated Evidently worker."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import platform
import sys
from types import ModuleType

import numpy as np


REFERENCE_ROWS = 240
CURRENT_ROWS = 160
FEATURE_COLUMNS = ["feature_0001", "feature_0002", "feature_0003"]


def _load_adapter() -> ModuleType:
    local_copy = Path(__file__).with_name("monitoring_adapter.py")
    repository_copy = (
        Path(__file__).resolve().parents[3]
        / "packages"
        / "python"
        / "nunmai_adapters"
        / "monitoring.py"
    )
    adapter_path = local_copy if local_copy.is_file() else repository_copy
    if not adapter_path.is_file():
        raise RuntimeError("monitoring adapter source is missing")
    spec = importlib.util.spec_from_file_location(
        "nunmai_evidently_monitoring_adapter",
        adapter_path,
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("monitoring adapter source cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _features(rows: int, *, offset: int, drift: float) -> np.ndarray:
    index = np.arange(rows, dtype=np.float64) + float(offset)
    return np.column_stack(
        (
            np.sin(index * 0.071) + drift,
            ((index.astype(np.int64) % 11) - 5).astype(np.float64),
            np.cos(index * 0.043) + np.sin(index * 0.017) * 0.1,
        )
    )


def _classification(rows: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    index = np.arange(rows, dtype=np.float64)
    labels = ((index.astype(np.int64) % 5) >= 2).astype(np.float64)
    logits = np.where(labels == 1, 1.8, -1.8) + np.sin(index * 0.13) * 0.35
    probabilities = 1.0 / (1.0 + np.exp(-logits))
    predictions = (probabilities >= 0.5).astype(np.float64)
    return labels, probabilities, predictions


def main() -> None:
    adapter = _load_adapter()
    reference_features = _features(REFERENCE_ROWS, offset=0, drift=0.0)
    current_features = _features(CURRENT_ROWS, offset=1000, drift=2.75)
    labels, probabilities, predicted_labels = _classification(CURRENT_ROWS)

    result = adapter.EvidentlyMonitoringEngine().run(
        reference_features=reference_features,
        current_features=current_features,
        feature_columns=FEATURE_COLUMNS,
        labels=labels,
        probabilities=probabilities,
        predicted_labels=predicted_labels,
        threshold=0.5,
    )
    if result.engine != "evidently" or result.engine_version != "0.7.21":
        raise RuntimeError("live engine identity does not match the reviewed pin")
    payload = json.loads(result.snapshot_json)
    if set(payload) != {
        "classification_performance",
        "data_drift",
        "engine",
        "engine_version",
        "schema_version",
    }:
        raise RuntimeError("native snapshot envelope changed")
    for section in ("data_drift", "classification_performance"):
        value = payload.get(section)
        if not isinstance(value, dict) or not value:
            raise RuntimeError(f"native snapshot section is empty: {section}")
    if not result.snapshot_json.endswith(b"\n"):
        raise RuntimeError("native snapshot is not canonically terminated")

    evidence = {
        "schema_version": "1.0.0",
        "passed": True,
        "engine": result.engine,
        "engine_version": result.engine_version,
        "python_version": platform.python_version(),
        "python_implementation": platform.python_implementation(),
        "platform_system": platform.system(),
        "platform_machine": platform.machine(),
        "reference_row_count": len(reference_features),
        "current_row_count": len(current_features),
        "label_row_count": len(labels),
        "positive_label_count": int(labels.sum()),
        "feature_count": len(FEATURE_COLUMNS),
        "snapshot_bytes": len(result.snapshot_json),
        "snapshot_sha256": hashlib.sha256(result.snapshot_json).hexdigest(),
        "presets": ["DataDriftPreset", "ClassificationPreset"],
    }
    print(json.dumps(evidence, sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    if not ((3, 10) <= sys.version_info[:2] < (3, 14)):
        raise SystemExit("Evidently acceptance requires Python 3.10-3.13")
    main()
