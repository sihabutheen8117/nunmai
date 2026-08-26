"""Traceable batch scoring from an exact validated model package."""

import csv
from datetime import UTC, datetime
import hashlib
from io import BytesIO, StringIO
import json
import math
from time import perf_counter
from collections.abc import Callable

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from nunmai_adapters.artifacts import ArtifactStore, ArtifactStoreError
from nunmai_adapters.batch_prediction import (
    BatchPredictionRuntime,
    BatchPredictionRuntimeError,
)
from nunmai_api.baseline_service import SERVICE_ACTOR_ID
from nunmai_api.model_package_service import (
    ModelPackagingError,
    validate_model_package_artifacts,
)
from nunmai_contracts.batch_prediction import (
    BATCH_OUTPUT_COLUMNS,
    BatchInputArtifact,
    BatchOutputArtifact,
    BatchPhaseTransition,
    BatchPredictionManifest,
    BatchPredictionPhase,
    BatchPredictionTelemetry,
    BatchProgress,
    batch_artifact_prefix,
)
from nunmai_contracts.batch_execution import BatchPredictionSubmission
from nunmai_contracts.governance import ModelStateAction, ModelVersionState
from nunmai_contracts.identifiers import idempotent_id
from nunmai_contracts.model_package import ModelPackageManifest, ModelPackageState
from nunmai_contracts.source_snapshot import contract_fingerprint


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _json_bytes(value: object) -> bytes:
    return (
        json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")


class BatchPredictionError(ValueError):
    def __init__(self, blockers: list[str]) -> None:
        self.blockers = sorted(set(blockers))
        super().__init__("; ".join(self.blockers))


def _artifact_matches(content: bytes, byte_size: int, sha256: str) -> bool:
    return len(content) == byte_size and hashlib.sha256(content).hexdigest() == sha256


def validate_batch_prediction_artifacts(
    artifact_store: ArtifactStore,
    manifest: BatchPredictionManifest,
) -> None:
    try:
        input_bytes = artifact_store.read_bytes(manifest.input_artifact.uri)
        output_bytes = artifact_store.read_bytes(manifest.output_artifact.uri)
        retained = BatchPredictionManifest.model_validate_json(
            artifact_store.read_bytes(manifest.manifest_uri)
        )
        table = pq.read_table(BytesIO(output_bytes))
    except (ArtifactStoreError, ValueError, pa.ArrowException, OSError) as exc:
        raise BatchPredictionError(["batch_prediction_evidence_invalid"]) from exc
    if (
        retained != manifest
        or not _artifact_matches(
            input_bytes,
            manifest.input_artifact.byte_size,
            manifest.input_artifact.sha256,
        )
        or not _artifact_matches(
            output_bytes,
            manifest.output_artifact.byte_size,
            manifest.output_artifact.sha256,
        )
        or table.num_rows != manifest.output_artifact.row_count
        or table.column_names != BATCH_OUTPUT_COLUMNS
    ):
        raise BatchPredictionError(["batch_prediction_evidence_mismatch"])


def read_batch_prediction_output(
    artifact_store: ArtifactStore,
    manifest: BatchPredictionManifest,
) -> bytes:
    validate_batch_prediction_artifacts(artifact_store, manifest)
    return artifact_store.read_bytes(manifest.output_artifact.uri)


class BatchPredictionService:
    version = "batch-prediction-v1"
    max_input_bytes = 10_000_000
    max_rows = 50_000

    def __init__(
        self,
        artifact_store: ArtifactStore,
        runtime: BatchPredictionRuntime,
        *,
        clock: Callable[[], datetime] = _utc_now,
        created_by: str = SERVICE_ACTOR_ID,
    ) -> None:
        self.artifact_store = artifact_store
        self.runtime = runtime
        self.clock = clock
        self.created_by = created_by

    def stage_submission(
        self,
        *,
        package: ModelPackageManifest,
        raw_csv: bytes,
        entity_key_column: str,
        event_time_column: str | None,
        requested_by: str,
        submitted_at: datetime,
        correlation_id: str,
        idempotency_key: str,
        retained: BatchPredictionSubmission | None = None,
    ) -> BatchPredictionSubmission:
        """Validate and publish the immutable input before queuing any worker."""

        input_sha256 = hashlib.sha256(raw_csv).hexdigest()
        if retained is not None:
            if (
                retained.organization_id != package.organization_id
                or retained.project_id != package.project_id
                or retained.deployment_id != package.deployment_id
                or retained.model_version_id != package.model_version_id
                or retained.package_manifest_sha256 != contract_fingerprint(package)
                or retained.input_artifact.sha256 != input_sha256
                or retained.input_artifact.entity_key_column != entity_key_column
                or retained.input_artifact.event_time_column != event_time_column
                or retained.idempotency_key != idempotency_key
            ):
                raise BatchPredictionError(["batch_prediction_retry_mismatch"])
            validate_model_package_artifacts(self.artifact_store, package)
            content = self.artifact_store.read_bytes(retained.input_artifact.uri)
            if not _artifact_matches(
                content,
                retained.input_artifact.byte_size,
                retained.input_artifact.sha256,
            ):
                raise BatchPredictionError(["batch_input_evidence_mismatch"])
            return retained

        blockers = self._package_blockers(package)
        if blockers:
            raise BatchPredictionError(blockers)
        try:
            validate_model_package_artifacts(self.artifact_store, package)
        except ModelPackagingError as exc:
            raise BatchPredictionError(exc.blockers) from exc
        if not raw_csv or len(raw_csv) > self.max_input_bytes:
            raise BatchPredictionError(["batch_input_size_invalid"])
        if (
            entity_key_column in package.serving_input_columns
            or event_time_column in package.serving_input_columns
            or event_time_column == entity_key_column
        ):
            raise BatchPredictionError(["batch_lineage_column_overlaps_model_input"])
        batch_job_id = idempotent_id(
            "run",
            package.organization_id,
            package.project_id,
            package.deployment_id,
            idempotency_key,
        )
        columns, rows = self._parse_csv(
            raw_csv,
            package.serving_input_columns,
            entity_key_column,
            event_time_column,
        )
        input_stored = self.artifact_store.put_immutable(
            f"{batch_artifact_prefix(package.organization_id, package.project_id, batch_job_id)}input.csv",
            raw_csv,
        )
        return BatchPredictionSubmission(
            batch_job_id=batch_job_id,
            organization_id=package.organization_id,
            project_id=package.project_id,
            deployment_id=package.deployment_id,
            model_version_id=package.model_version_id,
            package_manifest_sha256=contract_fingerprint(package),
            input_artifact=BatchInputArtifact(
                uri=input_stored.uri,
                byte_size=input_stored.byte_size,
                sha256=input_stored.sha256,
                row_count=len(rows),
                columns=columns,
                entity_key_column=entity_key_column,
                event_time_column=event_time_column,
            ),
            requested_by=requested_by,
            submitted_at=submitted_at,
            correlation_id=correlation_id,
            idempotency_key=idempotency_key,
        )

    def execute_staged(
        self,
        *,
        package: ModelPackageManifest,
        submission: BatchPredictionSubmission,
        attempt_count: int,
    ) -> BatchPredictionManifest:
        if (
            submission.organization_id != package.organization_id
            or submission.project_id != package.project_id
            or submission.deployment_id != package.deployment_id
            or submission.model_version_id != package.model_version_id
            or submission.package_manifest_sha256 != contract_fingerprint(package)
        ):
            raise BatchPredictionError(["batch_submission_package_mismatch"])
        try:
            raw_csv = self.artifact_store.read_bytes(submission.input_artifact.uri)
        except ArtifactStoreError as exc:
            raise BatchPredictionError(["batch_input_artifact_unavailable"]) from exc
        if not _artifact_matches(
            raw_csv,
            submission.input_artifact.byte_size,
            submission.input_artifact.sha256,
        ):
            raise BatchPredictionError(["batch_input_evidence_mismatch"])
        return self.execute(
            package=package,
            raw_csv=raw_csv,
            entity_key_column=submission.input_artifact.entity_key_column,
            event_time_column=submission.input_artifact.event_time_column,
            requested_by=submission.requested_by,
            submitted_at=submission.submitted_at,
            correlation_id=submission.correlation_id,
            idempotency_key=submission.idempotency_key,
            attempt_count=attempt_count,
        )

    def execute(
        self,
        *,
        package: ModelPackageManifest,
        raw_csv: bytes,
        entity_key_column: str,
        event_time_column: str | None,
        requested_by: str,
        submitted_at: datetime,
        correlation_id: str,
        idempotency_key: str,
        attempt_count: int = 1,
        retained: BatchPredictionManifest | None = None,
    ) -> BatchPredictionManifest:
        input_sha256 = hashlib.sha256(raw_csv).hexdigest()
        if retained is not None:
            if (
                retained.organization_id != package.organization_id
                or retained.project_id != package.project_id
                or retained.deployment_id != package.deployment_id
                or retained.package_manifest_sha256 != contract_fingerprint(package)
                or retained.input_artifact.sha256 != input_sha256
                or retained.input_artifact.entity_key_column != entity_key_column
                or retained.input_artifact.event_time_column != event_time_column
                or retained.idempotency_key != idempotency_key
            ):
                raise BatchPredictionError(["batch_prediction_retry_mismatch"])
            try:
                validate_model_package_artifacts(self.artifact_store, package)
            except ModelPackagingError as exc:
                raise BatchPredictionError(exc.blockers) from exc
            validate_batch_prediction_artifacts(self.artifact_store, retained)
            return retained

        blockers = self._package_blockers(package)
        if blockers:
            raise BatchPredictionError(blockers)
        try:
            validate_model_package_artifacts(self.artifact_store, package)
        except ModelPackagingError as exc:
            raise BatchPredictionError(exc.blockers) from exc
        if not raw_csv or len(raw_csv) > self.max_input_bytes:
            raise BatchPredictionError(["batch_input_size_invalid"])
        if (
            entity_key_column in package.serving_input_columns
            or event_time_column in package.serving_input_columns
            or event_time_column == entity_key_column
        ):
            raise BatchPredictionError(["batch_lineage_column_overlaps_model_input"])

        batch_job_id = idempotent_id(
            "run",
            package.organization_id,
            package.project_id,
            package.deployment_id,
            idempotency_key,
        )
        prefix = batch_artifact_prefix(
            package.organization_id,
            package.project_id,
            batch_job_id,
        )
        started_at = max(self.clock(), submitted_at)
        started_timer = perf_counter()
        columns, rows = self._parse_csv(
            raw_csv,
            package.serving_input_columns,
            entity_key_column,
            event_time_column,
        )
        input_stored = self.artifact_store.put_immutable(f"{prefix}input.csv", raw_csv)
        scoring_at = max(self.clock(), started_at)
        feature_rows = [
            {column: row[column] for column in package.serving_input_columns}
            for row in rows
        ]
        try:
            package_bundle = self.artifact_store.read_bytes(package.package_artifact.uri)
            result = self.runtime.predict(
                package=package,
                package_bundle=package_bundle,
                rows=feature_rows,
            )
        except (ArtifactStoreError, BatchPredictionRuntimeError) as exc:
            code = getattr(exc, "code", "batch_package_artifact_unavailable")
            raise BatchPredictionError([code]) from exc
        probabilities = np.asarray(result.probabilities, dtype=np.float64).reshape(-1)
        if (
            probabilities.shape != (len(rows),)
            or not np.all(np.isfinite(probabilities))
            or np.any(probabilities < 0)
            or np.any(probabilities > 1)
            or result.runtime_name != "bentoml_package"
            or result.packaged_model_sha256 != package.source_model_sha256
            or result.packaged_signature_sha256 != package.source_signature_sha256
            or result.packaged_transformer_sha256 != package.transformer_sha256
            or result.service_source_sha256 != package.service_source_sha256
            or result.preprocessor_source_sha256 != package.preprocessor_source_sha256
        ):
            raise BatchPredictionError(["batch_runtime_evidence_invalid"])

        completed_at = max(self.clock(), scoring_at)
        predicted_positive = probabilities >= package.signature.selected_threshold
        output_bytes = self._write_output(
            package=package,
            batch_job_id=batch_job_id,
            rows=rows,
            entity_key_column=entity_key_column,
            event_time_column=event_time_column,
            probabilities=probabilities,
            predicted_positive=predicted_positive,
            scored_at=completed_at,
        )
        output_stored = self.artifact_store.put_immutable(
            f"{prefix}predictions.parquet",
            output_bytes,
        )
        positive_count = int(np.sum(predicted_positive))
        duration_ms = max(0, int(round((perf_counter() - started_timer) * 1000)))
        package_sha256 = contract_fingerprint(package)
        manifest = BatchPredictionManifest(
            batch_job_id=batch_job_id,
            organization_id=package.organization_id,
            project_id=package.project_id,
            deployment_id=package.deployment_id,
            experiment_id=package.experiment_id,
            model_version_id=package.model_version_id,
            plan_id=package.plan_id,
            preparation_run_id=package.preparation_run_id,
            acceptance_transition_id=package.acceptance_transition.transition_id,
            approval_id=package.acceptance_transition.approval_id,
            acceptance_decision_id=(
                package.acceptance_transition.triggering_decision_id
            ),
            package_manifest_sha256=package_sha256,
            candidate_manifest_sha256=package.candidate_manifest_sha256,
            acceptance_transition_sha256=package.acceptance_transition_sha256,
            prepared_manifest_sha256=package.prepared_manifest_sha256,
            transformer_sha256=package.transformer_sha256,
            source_model_sha256=package.source_model_sha256,
            source_signature_sha256=package.source_signature_sha256,
            package_image_digest=package.image.image_digest,
            runtime_version=result.runtime_version,
            input_artifact=BatchInputArtifact(
                uri=input_stored.uri,
                byte_size=input_stored.byte_size,
                sha256=input_stored.sha256,
                row_count=len(rows),
                columns=columns,
                entity_key_column=entity_key_column,
                event_time_column=event_time_column,
            ),
            output_artifact=BatchOutputArtifact(
                uri=output_stored.uri,
                byte_size=output_stored.byte_size,
                sha256=output_stored.sha256,
                row_count=len(rows),
                columns=BATCH_OUTPUT_COLUMNS,
            ),
            telemetry=BatchPredictionTelemetry(
                row_count=len(rows),
                positive_prediction_count=positive_count,
                positive_prediction_rate=positive_count / len(rows),
                mean_positive_probability=float(np.mean(probabilities)),
                minimum_positive_probability=float(np.min(probabilities)),
                maximum_positive_probability=float(np.max(probabilities)),
                execution_duration_ms=duration_ms,
                input_byte_size=input_stored.byte_size,
                output_byte_size=output_stored.byte_size,
                transformed_features_sha256=result.transformed_features_sha256,
            ),
            progress=BatchProgress(
                total_rows=len(rows),
                completed_rows=len(rows),
                attempt_count=attempt_count,
            ),
            transitions=[
                BatchPhaseTransition(
                    phase=BatchPredictionPhase.SUBMITTED,
                    occurred_at=submitted_at,
                    completed_rows=0,
                ),
                BatchPhaseTransition(
                    phase=BatchPredictionPhase.VALIDATING,
                    occurred_at=started_at,
                    completed_rows=0,
                ),
                BatchPhaseTransition(
                    phase=BatchPredictionPhase.SCORING,
                    occurred_at=scoring_at,
                    completed_rows=0,
                ),
                BatchPhaseTransition(
                    phase=BatchPredictionPhase.SUCCEEDED,
                    occurred_at=completed_at,
                    completed_rows=len(rows),
                ),
            ],
            submitted_at=submitted_at,
            started_at=started_at,
            completed_at=completed_at,
            requested_by=requested_by,
            executed_by=self.created_by,
            correlation_id=correlation_id,
            idempotency_key=idempotency_key,
        )
        self.artifact_store.put_immutable(
            manifest.manifest_uri,
            _json_bytes(manifest.model_dump(mode="json")),
        )
        validate_batch_prediction_artifacts(self.artifact_store, manifest)
        return manifest

    @staticmethod
    def _package_blockers(package: ModelPackageManifest) -> list[str]:
        transition = package.acceptance_transition
        blockers: list[str] = []
        if package.state != ModelPackageState.PACKAGE_VALIDATED:
            blockers.append("model_package_is_not_validated")
        if transition.to_state != ModelVersionState.ACCEPTED:
            blockers.append("model_package_candidate_is_not_accepted")
        if transition.action != ModelStateAction.ACCEPT:
            blockers.append("model_package_acceptance_action_invalid")
        if not package.parity.passed:
            blockers.append("model_package_parity_not_passed")
        if package.production_traffic_authorized:
            blockers.append("model_package_contract_invalid")
        return blockers

    def _parse_csv(
        self,
        raw_csv: bytes,
        serving_columns: list[str],
        entity_key_column: str,
        event_time_column: str | None,
    ) -> tuple[list[str], list[dict[str, object]]]:
        try:
            text = raw_csv.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise BatchPredictionError(["batch_csv_must_be_utf8"]) from exc
        reader = csv.DictReader(StringIO(text, newline=""), strict=True)
        columns = reader.fieldnames
        if (
            columns is None
            or any(not column for column in columns)
            or len(set(columns)) != len(columns)
        ):
            raise BatchPredictionError(["batch_csv_header_invalid"])
        expected = set(serving_columns) | {entity_key_column}
        if event_time_column is not None:
            expected.add(event_time_column)
        if set(columns) != expected or len(columns) != len(expected):
            raise BatchPredictionError(["batch_csv_signature_mismatch"])
        parsed: list[dict[str, object]] = []
        try:
            for raw in reader:
                if len(parsed) >= self.max_rows:
                    raise BatchPredictionError(["batch_row_limit_exceeded"])
                if None in raw or set(raw) != set(columns):
                    raise BatchPredictionError(["batch_csv_row_shape_invalid"])
                row: dict[str, object] = {
                    column: (None if raw[column] == "" else raw[column])
                    for column in columns
                }
                entity = row[entity_key_column]
                if not isinstance(entity, str) or not entity.strip() or len(entity) > 500:
                    raise BatchPredictionError(["batch_entity_key_invalid"])
                row[entity_key_column] = entity
                if event_time_column is not None:
                    value = row[event_time_column]
                    if not isinstance(value, str):
                        raise BatchPredictionError(["batch_event_time_invalid"])
                    try:
                        parsed_time = datetime.fromisoformat(value.replace("Z", "+00:00"))
                    except ValueError as exc:
                        raise BatchPredictionError(["batch_event_time_invalid"]) from exc
                    if parsed_time.tzinfo is None:
                        raise BatchPredictionError(["batch_event_time_invalid"])
                    row[event_time_column] = parsed_time.astimezone(UTC)
                parsed.append(row)
        except csv.Error as exc:
            raise BatchPredictionError(["batch_csv_invalid"]) from exc
        if not parsed:
            raise BatchPredictionError(["batch_rows_missing"])
        return columns, parsed

    @staticmethod
    def _write_output(
        *,
        package: ModelPackageManifest,
        batch_job_id: str,
        rows: list[dict[str, object]],
        entity_key_column: str,
        event_time_column: str | None,
        probabilities: np.ndarray,
        predicted_positive: np.ndarray,
        scored_at: datetime,
    ) -> bytes:
        row_count = len(rows)
        package_sha256 = contract_fingerprint(package)
        approval_id = package.acceptance_transition.approval_id
        event_times = (
            [row[event_time_column] for row in rows]
            if event_time_column is not None
            else [None] * row_count
        )
        prediction_ids = [
            idempotent_id("prd", batch_job_id, str(index))
            for index in range(row_count)
        ]
        arrays = [
            pa.array(prediction_ids, type=pa.string()),
            pa.array([str(row[entity_key_column]) for row in rows], type=pa.string()),
            pa.array(event_times, type=pa.timestamp("us", tz="UTC")),
            pa.array([scored_at] * row_count, type=pa.timestamp("us", tz="UTC")),
            pa.array(probabilities.tolist(), type=pa.float64()),
            pa.array(predicted_positive.tolist(), type=pa.bool_()),
            pa.array([package.deployment_id] * row_count, type=pa.string()),
            pa.array([package.model_version_id] * row_count, type=pa.string()),
            pa.array([package_sha256] * row_count, type=pa.string()),
            pa.array([approval_id] * row_count, type=pa.string()),
            pa.array([package.plan_id] * row_count, type=pa.string()),
        ]
        table = pa.Table.from_arrays(arrays, names=BATCH_OUTPUT_COLUMNS)
        sink = pa.BufferOutputStream()
        pq.write_table(
            table,
            sink,
            compression="zstd",
            version="2.6",
            use_dictionary=False,
            write_statistics=True,
        )
        output = sink.getvalue().to_pybytes()
        if not output or not math.isfinite(float(np.mean(probabilities))):
            raise BatchPredictionError(["batch_output_invalid"])
        return output
