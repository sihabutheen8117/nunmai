"""Bounded live acceptance for the durable batch and Bento HTTP runtime."""

from __future__ import annotations

import hashlib
from importlib import metadata
from io import BytesIO
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
from urllib.error import URLError
from urllib.request import Request, urlopen
import zipfile

import numpy as np

from nunmai_adapters.autogluon_candidate import AutoGluonTabularTrainer
from nunmai_adapters.batch_prediction import BentoMLPackageBatchRuntime
from nunmai_adapters.bentoml_package import PREPROCESSOR_SOURCE, SERVICE_SOURCE
from nunmai_contracts.candidate import CandidateResourceBudget
from nunmai_contracts.model_package import (
    BinaryClassificationSignature,
    ModelPackageManifest,
    SignatureInput,
    SignatureOutput,
)


FEATURE_NAMES = ["feature_0001", "feature_0002", "feature_0003"]
RAW_NAMES = ["raw_signal", "raw_interaction", "raw_noise"]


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


def _transformer() -> dict[str, object]:
    return {
        "schema_version": "1.0.0",
        "plan_id": "pln_batch_worker_acceptance",
        "plan_sha256": "0" * 64,
        "training_partition_only_fit": True,
        "features": [
            {
                "source_column": source,
                "logical_type": "number",
                "transformation": "numeric",
                "imputation": {"strategy": "none", "value": None},
                "output_columns": [output],
            }
            for source, output in zip(RAW_NAMES, FEATURE_NAMES, strict=True)
        ],
    }


def _zip(files: dict[str, bytes]) -> bytes:
    output = BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in sorted(files.items()):
            archive.writestr(name, content)
    return output.getvalue()


def _wait_for_bento() -> None:
    deadline = time.monotonic() + 45
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with urlopen("http://127.0.0.1:3000/v1/readyz", timeout=1) as response:
                if response.status == 200:
                    return
        except (OSError, URLError) as exc:
            last_error = exc
        time.sleep(0.25)
    raise RuntimeError("BentoML readiness timed out") from last_error


def _http_predict(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    body = json.dumps({"rows": rows}, separators=(",", ":")).encode("utf-8")
    request = Request(
        "http://127.0.0.1:3000/v1/predict",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=30) as response:
        if response.status != 200:
            raise RuntimeError("BentoML prediction returned a non-success status")
        payload = json.loads(response.read())
    if not isinstance(payload, list):
        raise RuntimeError("BentoML prediction payload is not a list")
    return payload


def main() -> None:
    from nunmai_batch_worker.definitions import defs

    if defs.get_job_def("nunmai_batch_prediction").name != "nunmai_batch_prediction":
        raise RuntimeError("Dagster batch job is not loadable")

    train_features, train_target = _fixture(96, 0.0)
    validation_features, validation_target = _fixture(32, 1000.0)
    trainer = AutoGluonTabularTrainer()
    session = trainer.fit_select(
        feature_names=FEATURE_NAMES,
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
        model_bundle = session.export_model_bundle()
        transformer_json = json.dumps(
            _transformer(), sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        signature = BinaryClassificationSignature(
            model_version_id="mdl_11111111-1111-4111-8111-111111111111",
            engine_version=session.engine_version,
            selected_model_name=session.selected_model_name,
            inputs=[SignatureInput(name=name) for name in FEATURE_NAMES],
            outputs=[
                SignatureOutput(name="positive_probability", type="float64"),
                SignatureOutput(name="predicted_positive", type="boolean"),
            ],
            selected_threshold=0.5,
        )
        signature_json = signature.model_dump_json().encode("utf-8")
        package_bundle = _zip(
            {
                "candidate-model.zip": model_bundle,
                "signature.json": signature_json,
                "transformer.json": transformer_json,
                "service.py": SERVICE_SOURCE,
                "inference_transformer.py": PREPROCESSOR_SOURCE,
                "env/python/requirements.lock": Path(
                    "/opt/nunmai/requirements.lock"
                ).read_bytes(),
            }
        )
        package = ModelPackageManifest.model_construct(
            source_model_sha256=hashlib.sha256(model_bundle).hexdigest(),
            source_signature_sha256=hashlib.sha256(signature_json).hexdigest(),
            transformer_sha256=hashlib.sha256(transformer_json).hexdigest(),
            service_source_sha256=hashlib.sha256(SERVICE_SOURCE).hexdigest(),
            preprocessor_source_sha256=hashlib.sha256(PREPROCESSOR_SOURCE).hexdigest(),
            signature=signature,
            feature_columns=FEATURE_NAMES,
            candidate=SimpleNamespace(selected_model_name=session.selected_model_name),
            packager_version=metadata.version("bentoml"),
        )
        rows = [
            {
                raw_name: float(validation_features[row_index, column_index])
                for column_index, raw_name in enumerate(RAW_NAMES)
            }
            for row_index in range(len(validation_features))
        ]
        expected = session.predict_positive(validation_features)
        batch = BentoMLPackageBatchRuntime().predict(
            package=package,
            package_bundle=package_bundle,
            rows=rows,
        )
        if not np.allclose(batch.probabilities, expected, rtol=0, atol=1e-12):
            raise RuntimeError("durable batch runtime changed model probabilities")

        with TemporaryDirectory(prefix="nunmai-bento-http-") as directory:
            root = Path(directory)
            (root / "service.py").write_bytes(SERVICE_SOURCE)
            (root / "candidate-model.zip").write_bytes(model_bundle)
            (root / "signature.json").write_bytes(signature_json)
            (root / "transformer.json").write_bytes(transformer_json)
            (root / "inference_transformer.py").write_bytes(PREPROCESSOR_SOURCE)
            environment = os.environ.copy()
            environment["BENTOML_HOME"] = str(root / "bentoml-home")
            environment["BENTOML_DO_NOT_TRACK"] = "true"
            server = subprocess.Popen(
                [
                    "bentoml",
                    "serve",
                    "service:NunmaiModelService",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    "3000",
                ],
                cwd=root,
                env=environment,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                _wait_for_bento()
                http_rows = rows[:3]
                http_predictions = _http_predict(http_rows)
            finally:
                server.terminate()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=5)
        http_probabilities = np.asarray(
            [item["positive_probability"] for item in http_predictions],
            dtype=np.float64,
        )
        if not np.allclose(http_probabilities, expected[:3], rtol=0, atol=1e-12):
            raise RuntimeError("BentoML HTTP predictions changed model probabilities")
        evidence = {
            "schema_version": "1.0.0",
            "passed": True,
            "python_version": platform.python_version(),
            "platform_system": platform.system(),
            "platform_machine": platform.machine(),
            "autogluon_version": session.engine_version,
            "bentoml_version": metadata.version("bentoml"),
            "dagster_version": metadata.version("dagster"),
            "psycopg_version": metadata.version("psycopg"),
            "selected_model_name": session.selected_model_name,
            "batch_row_count": len(rows),
            "http_row_count": len(http_predictions),
            "maximum_batch_probability_delta": float(
                np.max(np.abs(batch.probabilities - expected))
            ),
            "maximum_http_probability_delta": float(
                np.max(np.abs(http_probabilities - expected[:3]))
            ),
            "package_bundle_bytes": len(package_bundle),
            "package_bundle_sha256": hashlib.sha256(package_bundle).hexdigest(),
            "transformed_features_sha256": batch.transformed_features_sha256,
        }
        print(json.dumps(evidence, sort_keys=True, separators=(",", ":")))
    finally:
        session.close()


if __name__ == "__main__":
    if not ((3, 10) <= sys.version_info[:2] < (3, 14)):
        raise SystemExit("batch-scoring acceptance requires Python 3.10-3.13")
    main()
