from datetime import timedelta
import hashlib
from io import BytesIO
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq
import pytest
from pydantic import ValidationError

from nunmai_adapters.batch_prediction import BatchPredictionResult
from nunmai_api.batch_prediction_service import (
    BatchPredictionError,
    BatchPredictionService,
)
from nunmai_api.model_package_service import BentoMLModelPackageService
from nunmai_contracts.governance import ModelVersionState
from tests.domain.test_model_package import FakeModelPackager, accepted_package_inputs


class FakeBatchPredictionRuntime:
    runtime_name = "bentoml_package"

    def __init__(self) -> None:
        self.calls = 0

    def predict(self, *, package, package_bundle, rows) -> BatchPredictionResult:
        self.calls += 1
        assert package_bundle == b"deterministic-bento-bundle"
        probabilities = np.asarray(
            [0.2 if index % 2 == 0 else 0.8 for index in range(len(rows))],
            dtype=np.float64,
        )
        return BatchPredictionResult(
            probabilities=probabilities,
            transformed_features_sha256=hashlib.sha256(b"features").hexdigest(),
            packaged_model_sha256=package.source_model_sha256,
            packaged_signature_sha256=package.source_signature_sha256,
            packaged_transformer_sha256=package.transformer_sha256,
            service_source_sha256=package.service_source_sha256,
            preprocessor_source_sha256=package.preprocessor_source_sha256,
            runtime_name=self.runtime_name,
            runtime_version=package.packager_version,
        )


def validated_package(tmp_path: Path):
    store, _, prepared, candidate, transition = accepted_package_inputs(tmp_path)
    package = BentoMLModelPackageService(
        store,
        FakeModelPackager(),
        clock=lambda: transition.transitioned_at + timedelta(seconds=1),
    ).execute(
        candidate=candidate,
        acceptance_transition=transition,
        prepared=prepared,
        current_model_state=ModelVersionState.ACCEPTED,
    )
    return store, package


def batch_csv(serving_columns: list[str]) -> bytes:
    header = ["customer_ref", "event_time", *serving_columns]
    values = [
        ["customer-001", "2026-08-24T12:00:00Z", *(["1"] * len(serving_columns))],
        ["customer-002", "2026-08-24T12:05:00+00:00", *(["2"] * len(serving_columns))],
    ]
    return ("\n".join([",".join(header), *[",".join(row) for row in values]]) + "\n").encode()


def test_validated_package_scores_traceable_parquet_and_retries_exactly(
    tmp_path: Path,
) -> None:
    store, package = validated_package(tmp_path)
    runtime = FakeBatchPredictionRuntime()
    now = package.created_at + timedelta(seconds=1)
    service = BatchPredictionService(store, runtime, clock=lambda: now)
    raw_csv = batch_csv(package.serving_input_columns)

    first = service.execute(
        package=package,
        raw_csv=raw_csv,
        entity_key_column="customer_ref",
        event_time_column="event_time",
        requested_by="usr_88888888-8888-4888-8888-888888888888",
        submitted_at=now,
        correlation_id="corr-batch-domain",
        idempotency_key="batch-domain-test-0001",
    )
    repeated = service.execute(
        package=package,
        raw_csv=raw_csv,
        entity_key_column="customer_ref",
        event_time_column="event_time",
        requested_by="usr_88888888-8888-4888-8888-888888888888",
        submitted_at=now,
        correlation_id="corr-batch-domain",
        idempotency_key="batch-domain-test-0001",
        retained=first,
    )

    assert repeated == first
    assert runtime.calls == 1
    assert first.state == "succeeded"
    assert first.progress.percent_complete == 100
    assert first.telemetry.raw_rows_logged is False
    assert first.production_traffic_authorized is False
    output = pq.read_table(BytesIO(store.read_bytes(first.output_artifact.uri)))
    assert output.num_rows == 2
    assert output.column("positive_probability").to_pylist() == [0.2, 0.8]
    assert output.column("predicted_positive").to_pylist() == [False, True]
    assert output.column("entity_key").to_pylist() == [
        "customer-001",
        "customer-002",
    ]
    assert len(set(output.column("prediction_id").to_pylist())) == 2
    assert set(output.column("model_version_id").to_pylist()) == {
        package.model_version_id
    }
    assert set(output.column("approval_id").to_pylist()) == {
        package.acceptance_transition.approval_id
    }

    invalid = first.model_dump(mode="python")
    invalid["production_traffic_authorized"] = True
    with pytest.raises(ValidationError):
        type(first).model_validate(invalid)


def test_batch_signature_event_time_and_retry_mismatches_fail_closed(
    tmp_path: Path,
) -> None:
    store, package = validated_package(tmp_path)
    runtime = FakeBatchPredictionRuntime()
    now = package.created_at + timedelta(seconds=1)
    service = BatchPredictionService(store, runtime, clock=lambda: now)
    raw_csv = batch_csv(package.serving_input_columns)

    with pytest.raises(BatchPredictionError, match="batch_csv_signature_mismatch"):
        service.execute(
            package=package,
            raw_csv=b"customer_ref,unexpected\ncustomer-1,1\n",
            entity_key_column="customer_ref",
            event_time_column=None,
            requested_by="usr_88888888-8888-4888-8888-888888888888",
            submitted_at=now,
            correlation_id="corr-batch-invalid",
            idempotency_key="batch-domain-test-0002",
        )
    assert runtime.calls == 0

    invalid_time = raw_csv.replace(b"2026-08-24T12:00:00Z", b"2026-08-24")
    with pytest.raises(BatchPredictionError, match="batch_event_time_invalid"):
        service.execute(
            package=package,
            raw_csv=invalid_time,
            entity_key_column="customer_ref",
            event_time_column="event_time",
            requested_by="usr_88888888-8888-4888-8888-888888888888",
            submitted_at=now,
            correlation_id="corr-batch-invalid",
            idempotency_key="batch-domain-test-0003",
        )

    retained = service.execute(
        package=package,
        raw_csv=raw_csv,
        entity_key_column="customer_ref",
        event_time_column="event_time",
        requested_by="usr_88888888-8888-4888-8888-888888888888",
        submitted_at=now,
        correlation_id="corr-batch-invalid",
        idempotency_key="batch-domain-test-0004",
    )
    with pytest.raises(BatchPredictionError, match="batch_prediction_retry_mismatch"):
        service.execute(
            package=package,
            raw_csv=raw_csv + b"\n",
            entity_key_column="customer_ref",
            event_time_column="event_time",
            requested_by="usr_88888888-8888-4888-8888-888888888888",
            submitted_at=now,
            correlation_id="corr-batch-invalid",
            idempotency_key="batch-domain-test-0004",
            retained=retained,
        )
