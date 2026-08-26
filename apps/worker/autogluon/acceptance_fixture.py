"""Bounded live-engine acceptance fixture for the isolated AutoGluon worker."""

from __future__ import annotations

import hashlib
from io import BytesIO
import json
import platform
import sys
import zipfile

import numpy as np

from nunmai_adapters.autogluon_candidate import AutoGluonTabularTrainer
from nunmai_contracts.candidate import CandidateResourceBudget


def _fixture(rows: int, offset: float) -> tuple[np.ndarray, np.ndarray]:
    index = np.arange(rows, dtype=np.float64) + offset
    signal = np.sin(index * 0.37) + np.cos(index * 0.11)
    interaction = ((index.astype(np.int64) % 7) - 3).astype(np.float64)
    noise = np.sin(index * 1.71) * 0.05
    features = np.column_stack((signal, interaction, noise))
    target = ((signal + 0.22 * interaction + noise) > 0).astype(np.float64)
    if len(np.unique(target)) != 2:
        raise RuntimeError("acceptance fixture must contain both binary classes")
    return features, target


def main() -> None:
    train_features, train_target = _fixture(96, 0.0)
    validation_features, validation_target = _fixture(32, 1000.0)
    trainer = AutoGluonTabularTrainer()
    session = trainer.fit_select(
        feature_names=["feature_0001", "feature_0002", "feature_0003"],
        train_features=train_features,
        train_target=train_target,
        validation_features=validation_features,
        validation_target=validation_target,
        random_seed=1729,
        budget=CandidateResourceBudget(
            time_limit_seconds=120,
            cpu_count=2,
            memory_limit_gb=4,
            gpu_count=0,
            candidate_limit=2,
            max_estimated_cost_usd=1,
            cpu_hour_cost_usd=0.05,
            gpu_hour_cost_usd=0,
        ),
        allowed_model_types=["GBM"],
    )
    try:
        probabilities = session.predict_positive(validation_features)
        if probabilities.shape != (len(validation_features),):
            raise RuntimeError("live probabilities have an invalid shape")
        if not np.all(np.isfinite(probabilities)):
            raise RuntimeError("live probabilities are not finite")
        if np.any(probabilities < 0) or np.any(probabilities > 1):
            raise RuntimeError("live probabilities fall outside [0, 1]")
        bundle = session.export_model_bundle()
        with zipfile.ZipFile(BytesIO(bundle)) as archive:
            names = archive.namelist()
            if not names or any(name.startswith("/") or ".." in name.split("/") for name in names):
                raise RuntimeError("deployment bundle contains an invalid archive path")
            if any(name.endswith("utils/data/X.pkl") for name in names):
                raise RuntimeError("deployment bundle retained cached training data")
        evidence = {
            "schema_version": "1.0.0",
            "passed": True,
            "engine": trainer.engine_name,
            "engine_version": session.engine_version,
            "python_version": platform.python_version(),
            "python_implementation": platform.python_implementation(),
            "platform_system": platform.system(),
            "platform_machine": platform.machine(),
            "selected_model_name": session.selected_model_name,
            "selected_model_type": session.selected_model_type,
            "trained_model_count": len(session.leaderboard),
            "feature_importance_count": len(session.feature_importance),
            "validation_row_count": len(validation_features),
            "probability_min": float(np.min(probabilities)),
            "probability_max": float(np.max(probabilities)),
            "training_duration_seconds": session.training_duration_seconds,
            "validation_latency_ms_per_row": session.validation_inference_latency_ms_per_row,
            "deployment_bundle_bytes": len(bundle),
            "deployment_bundle_sha256": hashlib.sha256(bundle).hexdigest(),
            "deployment_archive_entry_count": len(names),
        }
        print(json.dumps(evidence, sort_keys=True, separators=(",", ":")))
    finally:
        session.close()


if __name__ == "__main__":
    if not ((3, 10) <= sys.version_info[:2] < (3, 14)):
        raise SystemExit("AutoGluon acceptance requires Python 3.10-3.13")
    main()
