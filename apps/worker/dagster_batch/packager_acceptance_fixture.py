"""Build one synthetic model through the real BentoML CLI packager."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import sys

import numpy as np

from acceptance_fixture import FEATURE_NAMES, RAW_NAMES, _fixture, _transformer
from nunmai_adapters.autogluon_candidate import AutoGluonTabularTrainer
from nunmai_adapters.bentoml_package import (
    PREPROCESSOR_SOURCE,
    SERVICE_SOURCE,
    BentoMLCliPackager,
)
from nunmai_contracts.candidate import CandidateResourceBudget
from nunmai_contracts.model_package import (
    BinaryClassificationSignature,
    SignatureInput,
    SignatureOutput,
)


TOLERANCE = 1e-12


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--probe-path",
        type=Path,
        required=True,
        help="Ephemeral synthetic request used by the digest-only image check.",
    )
    return parser.parse_args()


def _write_github_output(name: str, value: str) -> None:
    output = os.environ.get("GITHUB_OUTPUT")
    if not output:
        return
    with Path(output).open("a", encoding="utf-8") as stream:
        stream.write(f"{name}={value}\n")


def main() -> None:
    arguments = _arguments()
    train_features, train_target = _fixture(96, 0.0)
    validation_features, validation_target = _fixture(32, 1000.0)
    parity_features = validation_features[:3]
    parity_rows = [
        {
            raw_name: float(parity_features[row_index, column_index])
            for column_index, raw_name in enumerate(RAW_NAMES)
        }
        for row_index in range(len(parity_features))
    ]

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
            model_version_id="mdl_22222222-2222-4222-8222-222222222222",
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
        result = BentoMLCliPackager().build_and_verify(
            deployment_id="dep_11111111-1111-4111-8111-111111111111",
            model_version_id=signature.model_version_id,
            selected_model_name=session.selected_model_name,
            selected_threshold=signature.selected_threshold,
            feature_names=FEATURE_NAMES,
            model_bundle=model_bundle,
            signature_json=signature_json,
            transformer_json=transformer_json,
            parity_raw_rows=parity_rows,
            parity_features=parity_features,
        )
        expected = session.predict_positive(parity_features)
        if not np.allclose(result.packaged_features, parity_features, rtol=0, atol=TOLERANCE):
            raise RuntimeError("packaged transformer changed parity features")
        if not np.allclose(result.source_probabilities, expected, rtol=0, atol=TOLERANCE):
            raise RuntimeError("source package prediction changed probabilities")
        if not np.allclose(
            result.packaged_probabilities, expected, rtol=0, atol=TOLERANCE
        ):
            raise RuntimeError("exported Bento changed model probabilities")
        expected_hashes = {
            "model": hashlib.sha256(model_bundle).hexdigest(),
            "signature": hashlib.sha256(signature_json).hexdigest(),
            "transformer": hashlib.sha256(transformer_json).hexdigest(),
            "service": hashlib.sha256(SERVICE_SOURCE).hexdigest(),
            "preprocessor": hashlib.sha256(PREPROCESSOR_SOURCE).hexdigest(),
        }
        actual_hashes = {
            "model": result.packaged_model_sha256,
            "signature": result.packaged_signature_sha256,
            "transformer": result.packaged_transformer_sha256,
            "service": result.service_source_sha256,
            "preprocessor": result.preprocessor_source_sha256,
        }
        if actual_hashes != expected_hashes:
            raise RuntimeError("exported Bento artifact hashes changed")
        if result.image_reference != f"nunmai/nunmai_11111111111141118111111111111111:22222222222242228222222222222222@{result.image_digest}":
            raise RuntimeError("packager returned an unexpected image identity")

        arguments.probe_path.write_text(
            json.dumps(
                {
                    "schema_version": "1.0.0",
                    "rows": parity_rows,
                    "expected_positive_probabilities": expected.tolist(),
                    "selected_threshold": signature.selected_threshold,
                    "absolute_tolerance": TOLERANCE,
                },
                sort_keys=True,
                separators=(",", ":"),
            ),
            encoding="utf-8",
        )
        _write_github_output("local_image_id", result.image_digest)
        _write_github_output("bento_tag", result.bento_tag)

        evidence = {
            "schema_version": "1.0.0",
            "passed": True,
            "production_traffic_authorized": False,
            "python_version": platform.python_version(),
            "platform_system": platform.system(),
            "platform_machine": platform.machine(),
            "autogluon_version": session.engine_version,
            "bentoml_version": result.packager_version,
            "selected_model_name": session.selected_model_name,
            "parity_row_count": len(parity_rows),
            "maximum_feature_delta": float(
                np.max(np.abs(result.packaged_features - parity_features))
            ),
            "maximum_probability_delta": float(
                np.max(np.abs(result.packaged_probabilities - expected))
            ),
            "package_bundle_bytes": len(result.package_bundle),
            "package_bundle_sha256": hashlib.sha256(result.package_bundle).hexdigest(),
            "dependency_lock_sha256": result.dependency_lock_sha256,
            "local_image_id": result.image_digest,
            "bento_tag": result.bento_tag,
        }
        print(json.dumps(evidence, sort_keys=True, separators=(",", ":")))
    finally:
        session.close()


if __name__ == "__main__":
    if not ((3, 10) <= sys.version_info[:2] < (3, 14)):
        raise SystemExit("BentoML packager acceptance requires Python 3.10-3.13")
    main()
