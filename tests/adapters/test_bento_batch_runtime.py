import hashlib
from io import BytesIO
import zipfile

import numpy as np
import pytest

from nunmai_adapters.batch_prediction import (
    BatchPredictionRuntimeError,
    BentoMLPackageBatchRuntime,
)
from nunmai_api.model_package_service import BentoMLModelPackageService
from nunmai_contracts.governance import ModelVersionState
from nunmai_contracts.model_package import ModelPackageManifest
from tests.domain.test_model_package import FakeModelPackager, accepted_package_inputs


def _bento(files: dict[str, bytes]) -> bytes:
    output = BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as archive:
        for name, content in files.items():
            archive.writestr(f"env/{name}", content)
    return output.getvalue()


def test_bento_batch_runtime_verifies_embedded_evidence_and_scores(
    tmp_path,
    monkeypatch,
) -> None:
    store, _, prepared, candidate, transition = accepted_package_inputs(tmp_path)
    package = BentoMLModelPackageService(store, FakeModelPackager()).execute(
        candidate=candidate,
        acceptance_transition=transition,
        prepared=prepared,
        current_model_state=ModelVersionState.ACCEPTED,
    )
    model = store.read_bytes(candidate.model_artifact.uri)
    signature = store.read_bytes(candidate.signature_artifact.uri)
    transformer = store.read_bytes(prepared.transformer.uri)
    service = b"verified service source"
    preprocessor = b"verified preprocessor source"
    package_payload = package.model_dump(mode="python")
    package_payload["service_source_sha256"] = hashlib.sha256(service).hexdigest()
    package_payload["preprocessor_source_sha256"] = hashlib.sha256(
        preprocessor
    ).hexdigest()
    verified_package = ModelPackageManifest.model_validate(package_payload)
    bundle = _bento(
        {
            "candidate-model.zip": model,
            "signature.json": signature,
            "transformer.json": transformer,
            "service.py": service,
            "inference_transformer.py": preprocessor,
        }
    )
    monkeypatch.setattr(
        "nunmai_adapters.batch_prediction._predict_bundle",
        lambda model_bundle, feature_names, selected_model_name, features: np.asarray(
            [0.25, 0.75], dtype=np.float64
        ),
    )

    result = BentoMLPackageBatchRuntime().predict(
        package=verified_package,
        package_bundle=bundle,
        rows=[
            {column: "1" for column in verified_package.serving_input_columns},
            {column: "2" for column in verified_package.serving_input_columns},
        ],
    )

    assert result.probabilities.tolist() == [0.25, 0.75]
    assert result.packaged_model_sha256 == verified_package.source_model_sha256
    assert result.packaged_transformer_sha256 == verified_package.transformer_sha256
    assert len(result.transformed_features_sha256) == 64

    tampered = _bento(
        {
            "candidate-model.zip": model,
            "signature.json": signature,
            "transformer.json": transformer,
            "service.py": b"changed",
            "inference_transformer.py": preprocessor,
        }
    )
    with pytest.raises(
        BatchPredictionRuntimeError,
        match="bentoml_batch_package_fingerprint_mismatch",
    ):
        BentoMLPackageBatchRuntime().predict(
            package=verified_package,
            package_bundle=tampered,
            rows=[{column: "1" for column in verified_package.serving_input_columns}],
        )
