"""Batch scoring boundary for an exact immutable Bento package."""

from dataclasses import dataclass
import hashlib
import json
from typing import Protocol, runtime_checkable

import numpy as np

from nunmai_adapters.bentoml_package import (
    _archive_files,
    _exact_member,
    _predict_bundle,
)
from nunmai_adapters.inference_transformer import transform_rows
from nunmai_contracts.model_package import (
    BinaryClassificationSignature,
    ModelPackageManifest,
)


class BatchPredictionRuntimeError(RuntimeError):
    """Safe, machine-readable failure at the isolated scoring boundary."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class BatchPredictionResult:
    probabilities: np.ndarray
    transformed_features_sha256: str
    packaged_model_sha256: str
    packaged_signature_sha256: str
    packaged_transformer_sha256: str
    service_source_sha256: str
    preprocessor_source_sha256: str
    runtime_name: str
    runtime_version: str


@runtime_checkable
class BatchPredictionRuntime(Protocol):
    runtime_name: str

    def predict(
        self,
        *,
        package: ModelPackageManifest,
        package_bundle: bytes,
        rows: list[dict[str, object]],
    ) -> BatchPredictionResult: ...


class BentoMLPackageBatchRuntime(BatchPredictionRuntime):
    """Execute the model, signature, and transformer embedded in one Bento."""

    runtime_name = "bentoml_package"

    def predict(
        self,
        *,
        package: ModelPackageManifest,
        package_bundle: bytes,
        rows: list[dict[str, object]],
    ) -> BatchPredictionResult:
        try:
            files = _archive_files(package_bundle)
            model_bundle = _exact_member(files, "candidate-model.zip")
            signature_json = _exact_member(files, "signature.json")
            transformer_json = _exact_member(files, "transformer.json")
            service_source = _exact_member(files, "service.py")
            preprocessor_source = _exact_member(files, "inference_transformer.py")
            signature = BinaryClassificationSignature.model_validate_json(signature_json)
            transformer = json.loads(transformer_json)
        except Exception as exc:
            code = getattr(exc, "code", "bentoml_batch_contract_invalid")
            raise BatchPredictionRuntimeError(code) from exc

        fingerprints = {
            "model": hashlib.sha256(model_bundle).hexdigest(),
            "signature": hashlib.sha256(signature_json).hexdigest(),
            "transformer": hashlib.sha256(transformer_json).hexdigest(),
            "service": hashlib.sha256(service_source).hexdigest(),
            "preprocessor": hashlib.sha256(preprocessor_source).hexdigest(),
        }
        if (
            fingerprints["model"] != package.source_model_sha256
            or fingerprints["signature"] != package.source_signature_sha256
            or fingerprints["transformer"] != package.transformer_sha256
            or fingerprints["service"] != package.service_source_sha256
            or fingerprints["preprocessor"] != package.preprocessor_source_sha256
            or signature != package.signature
        ):
            raise BatchPredictionRuntimeError("bentoml_batch_package_fingerprint_mismatch")

        try:
            typed_rows = _coerce_csv_rows(transformer, rows)
            features = transform_rows(transformer, typed_rows, package.feature_columns)
            probabilities = _predict_bundle(
                model_bundle,
                package.feature_columns,
                package.candidate.selected_model_name,
                features,
            )
        except Exception as exc:
            code = getattr(exc, "code", "bentoml_batch_prediction_failed")
            raise BatchPredictionRuntimeError(code) from exc
        feature_bytes = np.ascontiguousarray(features, dtype="<f8").tobytes(order="C")
        return BatchPredictionResult(
            probabilities=np.asarray(probabilities, dtype=np.float64),
            transformed_features_sha256=hashlib.sha256(feature_bytes).hexdigest(),
            packaged_model_sha256=fingerprints["model"],
            packaged_signature_sha256=fingerprints["signature"],
            packaged_transformer_sha256=fingerprints["transformer"],
            service_source_sha256=fingerprints["service"],
            preprocessor_source_sha256=fingerprints["preprocessor"],
            runtime_name=self.runtime_name,
            runtime_version=package.packager_version,
        )


def _coerce_csv_rows(
    transformer: dict[str, object],
    rows: list[dict[str, object]],
) -> list[dict[str, object]]:
    """Apply only unambiguous CSV scalar coercions before frozen preprocessing."""

    features = transformer.get("features")
    if not isinstance(features, list):
        raise BatchPredictionRuntimeError("bentoml_batch_transformer_invalid")
    logical_types: dict[str, object] = {}
    for feature in features:
        if not isinstance(feature, dict) or not isinstance(
            feature.get("source_column"), str
        ):
            raise BatchPredictionRuntimeError("bentoml_batch_transformer_invalid")
        logical_types[feature["source_column"]] = feature.get("logical_type")
    typed_rows: list[dict[str, object]] = []
    for row in rows:
        typed: dict[str, object] = {}
        for column, value in row.items():
            logical_type = logical_types.get(column)
            if value is None:
                typed[column] = None
            elif logical_type == "boolean" and isinstance(value, str):
                normalized = value.strip().casefold()
                if normalized not in {"true", "false"}:
                    raise BatchPredictionRuntimeError("batch_boolean_value_invalid")
                typed[column] = normalized == "true"
            else:
                typed[column] = value
        typed_rows.append(typed)
    return typed_rows
