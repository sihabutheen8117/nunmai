"""Delayed-label ingestion and aggregate monitoring report generation."""

from collections.abc import Callable
import csv
from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
from io import BytesIO, StringIO
import json
import math

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from nunmai_adapters.artifacts import ArtifactStore, ArtifactStoreError
from nunmai_adapters.batch_prediction import _coerce_csv_rows
from nunmai_adapters.inference_transformer import transform_rows
from nunmai_adapters.monitoring import MonitoringEngine, MonitoringEngineError
from nunmai_api.baseline_service import SERVICE_ACTOR_ID
from nunmai_api.batch_prediction_service import validate_batch_prediction_artifacts
from nunmai_contracts.baseline import BinaryClassificationMetrics
from nunmai_contracts.batch_prediction import (
    BATCH_OUTPUT_COLUMNS,
    BatchPredictionManifest,
)
from nunmai_contracts.identifiers import idempotent_id
from nunmai_contracts.model_package import ModelPackageManifest
from nunmai_contracts.pipeline_plan import PipelinePlan
from nunmai_contracts.monitoring import (
    DelayedLabelBatchManifest,
    FeatureDriftMetric,
    InputDriftSummary,
    LabelCoverage,
    MetricComparison,
    MonitoringArtifact,
    MonitoringReportManifest,
    PerformanceSummary,
    PredictionDriftSummary,
    monitoring_artifact_prefix,
)
from nunmai_contracts.prepared_dataset import (
    PreparedDatasetManifest,
    PreparedPartitionKind,
)
from nunmai_contracts.source_snapshot import contract_fingerprint


LABEL_COLUMNS = ["prediction_id", "observed_label", "observed_at"]


def _utc_now() -> datetime:
    return datetime.now(UTC)


class MonitoringError(ValueError):
    def __init__(self, blockers: list[str]) -> None:
        self.blockers = blockers
        super().__init__("; ".join(blockers))


@dataclass(frozen=True)
class DelayedLabelPublication:
    manifest: DelayedLabelBatchManifest
    prediction_membership_sha256s: tuple[str, ...]


def prediction_membership_sha256(
    prediction: BatchPredictionManifest,
    prediction_id: str,
) -> str:
    """Return a tenant/job-bound non-identifying overlap commitment."""

    material = "\0".join(
        (
            prediction.organization_id,
            prediction.project_id,
            prediction.batch_job_id,
            prediction_id,
        )
    ).encode("utf-8")
    return hashlib.sha256(material).hexdigest()


def _matches(content: bytes, artifact: MonitoringArtifact) -> bool:
    return (
        len(content) == artifact.byte_size
        and hashlib.sha256(content).hexdigest() == artifact.sha256
    )


def validate_label_artifacts(
    artifact_store: ArtifactStore,
    manifest: DelayedLabelBatchManifest,
) -> None:
    try:
        labels = artifact_store.read_bytes(manifest.label_artifact.uri)
        retained = artifact_store.read_bytes(manifest.manifest_uri)
    except ArtifactStoreError as exc:
        raise MonitoringError(["label_artifact_missing"]) from exc
    if not _matches(labels, manifest.label_artifact) or retained != (
        json.dumps(
            manifest.model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
    ).encode("utf-8"):
        raise MonitoringError(["label_artifact_fingerprint_mismatch"])


def validate_monitoring_artifacts(
    artifact_store: ArtifactStore,
    manifest: MonitoringReportManifest,
) -> None:
    try:
        snapshot = artifact_store.read_bytes(manifest.engine_snapshot.uri)
        retained = artifact_store.read_bytes(manifest.manifest_uri)
    except ArtifactStoreError as exc:
        raise MonitoringError(["monitoring_artifact_missing"]) from exc
    if not _matches(snapshot, manifest.engine_snapshot) or retained != (
        json.dumps(
            manifest.model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
    ).encode("utf-8"):
        raise MonitoringError(["monitoring_artifact_fingerprint_mismatch"])


class DelayedLabelService:
    version = "delayed-label-v2"
    max_input_bytes = 5_000_000

    def __init__(
        self,
        artifact_store: ArtifactStore,
        *,
        clock: Callable[[], datetime] = _utc_now,
        created_by: str = SERVICE_ACTOR_ID,
    ) -> None:
        self.artifact_store = artifact_store
        self.clock = clock
        self.created_by = created_by

    def ingest(
        self,
        *,
        prediction: BatchPredictionManifest,
        raw_csv: bytes,
        requested_by: str,
        correlation_id: str,
        idempotency_key: str,
        retained: DelayedLabelBatchManifest | None = None,
        existing_batches: list[DelayedLabelBatchManifest] | None = None,
    ) -> DelayedLabelPublication:
        if not raw_csv or len(raw_csv) > self.max_input_bytes:
            raise MonitoringError(["label_input_size_invalid"])
        validate_batch_prediction_artifacts(self.artifact_store, prediction)
        prediction_bytes = self.artifact_store.read_bytes(
            prediction.output_artifact.uri
        )
        try:
            prediction_table = pq.read_table(pa.BufferReader(prediction_bytes))
        except (pa.ArrowInvalid, pa.ArrowNotImplementedError) as exc:
            raise MonitoringError(["prediction_output_invalid"]) from exc
        if (
            prediction_table.column_names != BATCH_OUTPUT_COLUMNS
            or prediction_table.num_rows != prediction.output_artifact.row_count
        ):
            raise MonitoringError(["prediction_output_schema_mismatch"])
        prediction_ids = prediction_table.column("prediction_id").to_pylist()
        if len(set(prediction_ids)) != len(prediction_ids):
            raise MonitoringError(["prediction_ids_not_unique"])
        labels = self._parse_labels(raw_csv, set(prediction_ids))
        label_batch_id = idempotent_id(
            "lbl",
            prediction.organization_id,
            prediction.project_id,
            prediction.batch_job_id,
            idempotency_key,
        )
        encoded_labels = self._write_labels(labels)
        membership_sha256s = tuple(
            prediction_membership_sha256(prediction, item[0]) for item in labels
        )
        prefix = monitoring_artifact_prefix(
            prediction.organization_id,
            prediction.project_id,
            prediction.deployment_id,
        )
        label_uri = f"{prefix}labels/{label_batch_id}/labels.parquet"
        manifest_uri = f"{prefix}labels/{label_batch_id}/manifest.json"
        label_sha256 = hashlib.sha256(encoded_labels).hexdigest()
        if retained is not None:
            if (
                retained.label_batch_id != label_batch_id
                or retained.batch_job_id != prediction.batch_job_id
                or retained.prediction_manifest_sha256
                != contract_fingerprint(prediction)
                or retained.label_artifact.sha256 != label_sha256
                or retained.idempotency_key != idempotency_key
            ):
                raise MonitoringError(["label_idempotency_mismatch"])
            validate_label_artifacts(self.artifact_store, retained)
            return DelayedLabelPublication(retained, membership_sha256s)

        existing = sorted(
            existing_batches or [],
            key=lambda item: (item.sequence_number, item.label_batch_id),
        )
        labeled_prediction_ids: set[str] = set()
        previous: DelayedLabelBatchManifest | None = None
        for index, item in enumerate(existing, start=1):
            if (
                item.organization_id != prediction.organization_id
                or item.project_id != prediction.project_id
                or item.batch_job_id != prediction.batch_job_id
                or item.prediction_manifest_sha256
                != contract_fingerprint(prediction)
                or item.sequence_number != index
                or (
                    previous is not None
                    and (
                        item.previous_label_batch_id != previous.label_batch_id
                        or item.previous_label_manifest_sha256
                        != contract_fingerprint(previous)
                    )
                )
            ):
                raise MonitoringError(["label_increment_lineage_mismatch"])
            validate_label_artifacts(self.artifact_store, item)
            try:
                table = pq.read_table(
                    pa.BufferReader(
                        self.artifact_store.read_bytes(item.label_artifact.uri)
                    )
                )
            except (ArtifactStoreError, pa.ArrowInvalid, pa.ArrowNotImplementedError) as exc:
                raise MonitoringError(["label_artifact_invalid"]) from exc
            if table.column_names != LABEL_COLUMNS or table.num_rows != item.row_count:
                raise MonitoringError(["label_artifact_schema_mismatch"])
            item_ids = table.column("prediction_id").to_pylist()
            if len(set(item_ids)) != len(item_ids) or labeled_prediction_ids.intersection(
                item_ids
            ):
                raise MonitoringError(["label_increment_overlap_retained"])
            labeled_prediction_ids.update(item_ids)
            previous = item
        if labeled_prediction_ids.intersection(item[0] for item in labels):
            raise MonitoringError(["label_prediction_already_labeled"])
        cumulative_count = len(labeled_prediction_ids) + len(labels)
        if cumulative_count > prediction.output_artifact.row_count:
            raise MonitoringError(["label_cumulative_count_invalid"])

        stored = self.artifact_store.put_immutable(label_uri, encoded_labels)
        observed = [item[2] for item in labels]
        received_at = self.clock()
        positives = sum(1 for _, value, _ in labels if value)
        manifest = DelayedLabelBatchManifest(
            label_batch_id=label_batch_id,
            organization_id=prediction.organization_id,
            project_id=prediction.project_id,
            batch_job_id=prediction.batch_job_id,
            deployment_id=prediction.deployment_id,
            model_version_id=prediction.model_version_id,
            plan_id=prediction.plan_id,
            package_manifest_sha256=prediction.package_manifest_sha256,
            prediction_manifest_sha256=contract_fingerprint(prediction),
            prediction_output_sha256=prediction.output_artifact.sha256,
            label_artifact=MonitoringArtifact(
                uri=stored.uri,
                media_type="application/vnd.apache.parquet",
                byte_size=stored.byte_size,
                sha256=stored.sha256,
            ),
            manifest_uri=manifest_uri,
            row_count=len(labels),
            positive_count=positives,
            negative_count=len(labels) - positives,
            coverage=LabelCoverage(
                prediction_count=prediction.output_artifact.row_count,
                labeled_count=len(labels),
                coverage=len(labels) / prediction.output_artifact.row_count,
            ),
            sequence_number=len(existing) + 1,
            previous_label_batch_id=(
                previous.label_batch_id if previous is not None else None
            ),
            previous_label_manifest_sha256=(
                contract_fingerprint(previous) if previous is not None else None
            ),
            cumulative_coverage=LabelCoverage(
                prediction_count=prediction.output_artifact.row_count,
                labeled_count=cumulative_count,
                coverage=cumulative_count / prediction.output_artifact.row_count,
            ),
            earliest_observed_at=min(observed),
            latest_observed_at=max(observed),
            received_at=received_at,
            requested_by=requested_by,
            created_by=self.created_by,
            correlation_id=correlation_id,
            idempotency_key=idempotency_key,
        )
        self.artifact_store.put_immutable(
            manifest_uri,
            (
                json.dumps(
                    manifest.model_dump(mode="json"),
                    sort_keys=True,
                    separators=(",", ":"),
                )
                + "\n"
            ).encode("utf-8"),
        )
        return DelayedLabelPublication(manifest, membership_sha256s)

    @staticmethod
    def _parse_labels(
        raw_csv: bytes,
        prediction_ids: set[str],
    ) -> list[tuple[str, bool, datetime]]:
        try:
            text = raw_csv.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise MonitoringError(["label_csv_not_utf8"]) from exc
        try:
            reader = csv.DictReader(StringIO(text, newline=""))
            if reader.fieldnames != LABEL_COLUMNS:
                raise MonitoringError(["label_csv_signature_mismatch"])
            rows: list[tuple[str, bool, datetime]] = []
            seen: set[str] = set()
            for row in reader:
                prediction_id = (row.get("prediction_id") or "").strip()
                raw_label = (row.get("observed_label") or "").strip()
                raw_time = (row.get("observed_at") or "").strip()
                if prediction_id in seen:
                    raise MonitoringError(["label_prediction_id_duplicate"])
                if prediction_id not in prediction_ids:
                    raise MonitoringError(["label_prediction_id_unknown"])
                if raw_label not in {"0", "1"}:
                    raise MonitoringError(["label_value_not_binary"])
                try:
                    observed_at = datetime.fromisoformat(raw_time)
                except ValueError as exc:
                    raise MonitoringError(["label_observed_at_invalid"]) from exc
                if observed_at.tzinfo is None:
                    raise MonitoringError(["label_observed_at_timezone_required"])
                seen.add(prediction_id)
                rows.append(
                    (prediction_id, raw_label == "1", observed_at.astimezone(UTC))
                )
        except csv.Error as exc:
            raise MonitoringError(["label_csv_invalid"]) from exc
        if not rows:
            raise MonitoringError(["label_rows_required"])
        rows.sort(key=lambda item: item[0])
        return rows

    @staticmethod
    def _write_labels(labels: list[tuple[str, bool, datetime]]) -> bytes:
        table = pa.Table.from_arrays(
            [
                pa.array([item[0] for item in labels], type=pa.string()),
                pa.array([item[1] for item in labels], type=pa.bool_()),
                pa.array([item[2] for item in labels], type=pa.timestamp("us", tz="UTC")),
            ],
            names=LABEL_COLUMNS,
        )
        sink = pa.BufferOutputStream()
        pq.write_table(
            table,
            sink,
            compression="zstd",
            version="2.6",
            use_dictionary=False,
            write_statistics=True,
        )
        return sink.getvalue().to_pybytes()


class MonitoringReportService:
    version = "monitoring-report-v2"

    def __init__(
        self,
        artifact_store: ArtifactStore,
        engine: MonitoringEngine,
        *,
        clock: Callable[[], datetime] = _utc_now,
        created_by: str = SERVICE_ACTOR_ID,
    ) -> None:
        self.artifact_store = artifact_store
        self.engine = engine
        self.clock = clock
        self.created_by = created_by

    def create(
        self,
        *,
        prediction: BatchPredictionManifest,
        label_batches: list[DelayedLabelBatchManifest],
        package: ModelPackageManifest,
        prepared: PreparedDatasetManifest,
        plan: PipelinePlan,
        requested_by: str,
        correlation_id: str,
        idempotency_key: str,
        retained: MonitoringReportManifest | None = None,
    ) -> MonitoringReportManifest:
        if not label_batches:
            raise MonitoringError(["monitoring_label_batches_required"])
        ordered_labels = sorted(
            label_batches,
            key=lambda item: (item.sequence_number, item.label_batch_id),
        )
        labels = ordered_labels[-1]
        report_id = idempotent_id(
            "mon",
            prediction.organization_id,
            prediction.project_id,
            labels.label_batch_id,
            idempotency_key,
        )
        lineage = (
            labels.organization_id == prediction.organization_id == package.organization_id == prepared.organization_id
            and labels.project_id == prediction.project_id == package.project_id == prepared.project_id
            and labels.batch_job_id == prediction.batch_job_id
            and labels.deployment_id == prediction.deployment_id == package.deployment_id
            and labels.model_version_id == prediction.model_version_id == package.model_version_id
            and labels.plan_id == prediction.plan_id == package.plan_id == prepared.plan_id
            and plan.plan_id == labels.plan_id
            and plan.organization_id == labels.organization_id
            and plan.project_id == labels.project_id
            and package.preparation_run_id == prepared.preparation_run_id
            and labels.package_manifest_sha256 == contract_fingerprint(package)
            and labels.prediction_manifest_sha256 == contract_fingerprint(prediction)
            and package.prepared_manifest_sha256 == contract_fingerprint(prepared)
            and len(ordered_labels) == labels.sequence_number
        )
        previous: DelayedLabelBatchManifest | None = None
        for index, item in enumerate(ordered_labels, start=1):
            lineage = lineage and (
                item.organization_id == labels.organization_id
                and item.project_id == labels.project_id
                and item.batch_job_id == labels.batch_job_id
                and item.sequence_number == index
                and (
                    previous is None
                    or (
                        item.previous_label_batch_id == previous.label_batch_id
                        and item.previous_label_manifest_sha256
                        == contract_fingerprint(previous)
                    )
                )
            )
            previous = item
        if not lineage:
            raise MonitoringError(["monitoring_lineage_mismatch"])
        validate_batch_prediction_artifacts(self.artifact_store, prediction)
        for item in ordered_labels:
            validate_label_artifacts(self.artifact_store, item)
        if retained is not None:
            if (
                retained.monitoring_report_id != report_id
                or retained.label_manifest_sha256 != contract_fingerprint(labels)
                or retained.idempotency_key != idempotency_key
            ):
                raise MonitoringError(["monitoring_idempotency_mismatch"])
            validate_monitoring_artifacts(self.artifact_store, retained)
            return retained

        try:
            prediction_table = pq.read_table(
                pa.BufferReader(
                    self.artifact_store.read_bytes(prediction.output_artifact.uri)
                )
            )
        except (ArtifactStoreError, pa.ArrowInvalid, pa.ArrowNotImplementedError) as exc:
            raise MonitoringError(["monitoring_join_artifact_invalid"]) from exc
        label_by_id: dict[str, bool] = {}
        for item in ordered_labels:
            try:
                label_table = pq.read_table(
                    pa.BufferReader(
                        self.artifact_store.read_bytes(item.label_artifact.uri)
                    )
                )
            except (ArtifactStoreError, pa.ArrowInvalid, pa.ArrowNotImplementedError) as exc:
                raise MonitoringError(["monitoring_join_artifact_invalid"]) from exc
            if (
                label_table.column_names != LABEL_COLUMNS
                or label_table.num_rows != item.row_count
            ):
                raise MonitoringError(["label_artifact_schema_mismatch"])
            item_ids = label_table.column("prediction_id").to_pylist()
            item_values = label_table.column("observed_label").to_pylist()
            if len(set(item_ids)) != len(item_ids) or any(
                prediction_id in label_by_id for prediction_id in item_ids
            ):
                raise MonitoringError(["monitoring_label_batches_overlap"])
            label_by_id.update(zip(item_ids, item_values, strict=True))
        prediction_ids = prediction_table.column("prediction_id").to_pylist()
        selected = [index for index, item in enumerate(prediction_ids) if item in label_by_id]
        target = np.asarray(
            [float(label_by_id[prediction_ids[index]]) for index in selected],
            dtype=np.float64,
        )
        cumulative_coverage = labels.cumulative_coverage or labels.coverage
        if (
            len(target) != len(label_by_id)
            or len(target) != cumulative_coverage.labeled_count
            or not np.any(target == 0)
            or not np.any(target == 1)
        ):
            raise MonitoringError(["monitoring_labels_require_both_classes"])
        probabilities_all = np.asarray(
            prediction_table.column("positive_probability").to_numpy(zero_copy_only=False),
            dtype=np.float64,
        )
        probabilities = probabilities_all[selected]
        threshold = package.signature.selected_threshold
        predicted_labels = probabilities >= threshold

        reference_features = self._reference_features(prepared)
        current_features = self._current_features(prediction, package, prepared)
        try:
            engine_result = self.engine.run(
                reference_features=reference_features,
                current_features=current_features,
                feature_columns=prepared.feature_columns,
                labels=target,
                probabilities=probabilities,
                predicted_labels=predicted_labels,
                threshold=threshold,
            )
        except MonitoringEngineError as exc:
            raise MonitoringError([exc.code]) from exc
        if engine_result.engine != "evidently" or not engine_result.snapshot_json:
            raise MonitoringError(["monitoring_engine_result_invalid"])

        test_metric = next(
            item
            for item in package.candidate.metrics
            if item.partition == PreparedPartitionKind.TEST
        )
        performance = self._performance(target, probabilities, threshold, test_metric)
        psi_threshold = plan.monitoring.alert_thresholds.get("psi", 0.2)
        prediction_threshold = plan.monitoring.alert_thresholds.get(
            "prediction_positive_rate_delta",
            0.1,
        )
        input_drift = self._input_drift(
            reference_features,
            current_features,
            prepared.feature_columns,
            psi_threshold,
        )
        reference_positive_rate = (
            test_metric.true_positive + test_metric.false_positive
        ) / test_metric.row_count
        current_positive_rate = prediction.telemetry.positive_prediction_rate
        prediction_delta = abs(current_positive_rate - reference_positive_rate)

        prefix = monitoring_artifact_prefix(
            prediction.organization_id,
            prediction.project_id,
            prediction.deployment_id,
        )
        report_prefix = f"{prefix}reports/{report_id}/"
        snapshot = self.artifact_store.put_immutable(
            f"{report_prefix}evidently.json",
            engine_result.snapshot_json,
        )
        manifest = MonitoringReportManifest(
            monitoring_report_id=report_id,
            organization_id=prediction.organization_id,
            project_id=prediction.project_id,
            batch_job_id=prediction.batch_job_id,
            label_batch_id=labels.label_batch_id,
            deployment_id=prediction.deployment_id,
            model_version_id=prediction.model_version_id,
            plan_id=prediction.plan_id,
            preparation_run_id=prepared.preparation_run_id,
            package_manifest_sha256=contract_fingerprint(package),
            prediction_manifest_sha256=contract_fingerprint(prediction),
            label_manifest_sha256=contract_fingerprint(labels),
            label_batch_ids=[item.label_batch_id for item in ordered_labels],
            label_manifest_sha256s=[
                contract_fingerprint(item) for item in ordered_labels
            ],
            prepared_manifest_sha256=contract_fingerprint(prepared),
            candidate_manifest_sha256=contract_fingerprint(package.candidate),
            reference_row_count=reference_features.shape[0],
            current_row_count=current_features.shape[0],
            labeled_row_count=len(target),
            label_coverage=len(target) / current_features.shape[0],
            input_drift=input_drift,
            prediction_drift=PredictionDriftSummary(
                reference_positive_rate=reference_positive_rate,
                current_positive_rate=current_positive_rate,
                absolute_delta=prediction_delta,
                threshold=prediction_threshold,
                drift_detected=prediction_delta >= prediction_threshold,
            ),
            performance=performance,
            engine_version=engine_result.engine_version,
            engine_snapshot=MonitoringArtifact(
                uri=snapshot.uri,
                media_type="application/json",
                byte_size=snapshot.byte_size,
                sha256=snapshot.sha256,
            ),
            manifest_uri=f"{report_prefix}manifest.json",
            created_at=self.clock(),
            created_by=self.created_by,
            requested_by=requested_by,
            correlation_id=correlation_id,
            idempotency_key=idempotency_key,
        )
        self.artifact_store.put_immutable(
            manifest.manifest_uri,
            (
                json.dumps(
                    manifest.model_dump(mode="json"),
                    sort_keys=True,
                    separators=(",", ":"),
                )
                + "\n"
            ).encode("utf-8"),
        )
        return manifest

    def _reference_features(self, prepared: PreparedDatasetManifest) -> np.ndarray:
        partition = next(
            item for item in prepared.partitions if item.kind == PreparedPartitionKind.TEST
        )
        try:
            content = self.artifact_store.read_bytes(partition.uri)
        except ArtifactStoreError as exc:
            raise MonitoringError(["monitoring_reference_missing"]) from exc
        if len(content) != partition.byte_size or hashlib.sha256(content).hexdigest() != partition.sha256:
            raise MonitoringError(["monitoring_reference_fingerprint_mismatch"])
        try:
            table = pq.read_table(
                pa.BufferReader(content),
                columns=prepared.feature_columns,
            )
        except (pa.ArrowInvalid, pa.ArrowNotImplementedError) as exc:
            raise MonitoringError(["monitoring_reference_invalid"]) from exc
        return self._matrix(table, prepared.feature_columns, "monitoring_reference_invalid")

    def _current_features(
        self,
        prediction: BatchPredictionManifest,
        package: ModelPackageManifest,
        prepared: PreparedDatasetManifest,
    ) -> np.ndarray:
        try:
            transformer_bytes = self.artifact_store.read_bytes(
                prepared.transformer.uri
            )
            input_bytes = self.artifact_store.read_bytes(
                prediction.input_artifact.uri
            )
        except ArtifactStoreError as exc:
            raise MonitoringError(["monitoring_current_artifact_missing"]) from exc
        if (
            len(transformer_bytes) != prepared.transformer.byte_size
            or hashlib.sha256(transformer_bytes).hexdigest() != prepared.transformer.sha256
            or prepared.transformer.sha256 != package.transformer_sha256
        ):
            raise MonitoringError(["monitoring_transformer_fingerprint_mismatch"])
        try:
            transformer = json.loads(transformer_bytes)
            text = input_bytes.decode("utf-8-sig")
            reader = csv.DictReader(StringIO(text, newline=""))
            rows = [
                {name: row[name] if row[name] != "" else None for name in package.serving_input_columns}
                for row in reader
            ]
            typed = _coerce_csv_rows(transformer, rows)
            return transform_rows(transformer, typed, prepared.feature_columns)
        except Exception as exc:
            raise MonitoringError(["monitoring_current_features_invalid"]) from exc

    @staticmethod
    def _matrix(table: pa.Table, columns: list[str], code: str) -> np.ndarray:
        try:
            matrix = np.column_stack(
                [
                    np.asarray(table.column(name).to_numpy(zero_copy_only=False), dtype=np.float64)
                    for name in columns
                ]
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise MonitoringError([code]) from exc
        if matrix.shape != (table.num_rows, len(columns)) or not np.all(np.isfinite(matrix)):
            raise MonitoringError([code])
        return matrix

    @staticmethod
    def _psi(reference: np.ndarray, current: np.ndarray) -> float:
        unique = np.unique(reference)
        if len(unique) <= 10:
            categories = np.union1d(unique, np.unique(current))
            reference_counts = np.asarray([np.sum(reference == item) for item in categories])
            current_counts = np.asarray([np.sum(current == item) for item in categories])
        else:
            edges = np.unique(np.quantile(reference, np.linspace(0, 1, 11)))
            if len(edges) < 2:
                return 0.0
            edges[0] = -np.inf
            edges[-1] = np.inf
            reference_counts, _ = np.histogram(reference, bins=edges)
            current_counts, _ = np.histogram(current, bins=edges)
        reference_share = np.maximum(reference_counts / len(reference), 1e-6)
        current_share = np.maximum(current_counts / len(current), 1e-6)
        return float(np.sum((current_share - reference_share) * np.log(current_share / reference_share)))

    def _input_drift(
        self,
        reference: np.ndarray,
        current: np.ndarray,
        columns: list[str],
        threshold: float,
    ) -> InputDriftSummary:
        scores = [self._psi(reference[:, index], current[:, index]) for index in range(len(columns))]
        drifted = sum(score >= threshold for score in scores)
        top = sorted(zip(columns, scores, strict=True), key=lambda item: (-item[1], item[0]))[:20]
        return InputDriftSummary(
            threshold=threshold,
            feature_count=len(columns),
            drifted_feature_count=drifted,
            drifted_feature_share=drifted / len(columns),
            dataset_drift_detected=drifted / len(columns) >= 0.5,
            top_features=[
                FeatureDriftMetric(
                    feature=name,
                    score=score,
                    threshold=threshold,
                    drift_detected=score >= threshold,
                )
                for name, score in top
            ],
        )

    @staticmethod
    def _roc_auc(target: np.ndarray, probabilities: np.ndarray) -> float:
        order = np.argsort(probabilities, kind="stable")
        sorted_probabilities = probabilities[order]
        ranks = np.empty(len(target), dtype=np.float64)
        start = 0
        while start < len(target):
            end = start + 1
            while end < len(target) and sorted_probabilities[end] == sorted_probabilities[start]:
                end += 1
            ranks[order[start:end]] = (start + 1 + end) / 2.0
            start = end
        positives = int(np.sum(target))
        negatives = len(target) - positives
        return float(
            (np.sum(ranks[target == 1.0]) - positives * (positives + 1) / 2.0)
            / (positives * negatives)
        )

    @staticmethod
    def _pr_auc(target: np.ndarray, probabilities: np.ndarray) -> float:
        order = np.argsort(-probabilities, kind="stable")
        sorted_target = target[order]
        sorted_probabilities = probabilities[order]
        positives = float(np.sum(target))
        true_positive = 0.0
        false_positive = 0.0
        previous_recall = 0.0
        score = 0.0
        start = 0
        while start < len(target):
            end = start + 1
            while end < len(target) and sorted_probabilities[end] == sorted_probabilities[start]:
                end += 1
            group_positive = float(np.sum(sorted_target[start:end]))
            true_positive += group_positive
            false_positive += (end - start) - group_positive
            recall = true_positive / positives
            precision = true_positive / (true_positive + false_positive)
            score += (recall - previous_recall) * precision
            previous_recall = recall
            start = end
        return score

    def _performance(
        self,
        target: np.ndarray,
        probabilities: np.ndarray,
        threshold: float,
        reference: BinaryClassificationMetrics,
    ) -> PerformanceSummary:
        predicted = probabilities >= threshold
        positive = target == 1
        tp = int(np.sum(predicted & positive))
        fp = int(np.sum(predicted & ~positive))
        tn = int(np.sum(~predicted & ~positive))
        fn = int(np.sum(~predicted & positive))
        clipped = np.clip(probabilities, 1e-15, 1 - 1e-15)
        current = {
            "roc_auc": self._roc_auc(target, probabilities),
            "pr_auc": self._pr_auc(target, probabilities),
            "brier_score": float(np.mean((probabilities - target) ** 2)),
            "log_loss": float(-np.mean(target * np.log(clipped) + (1 - target) * np.log(1 - clipped))),
            "accuracy": (tp + tn) / len(target),
        }
        return PerformanceSummary(
            row_count=len(target),
            positive_count=int(np.sum(target)),
            negative_count=len(target) - int(np.sum(target)),
            threshold=threshold,
            true_positive=tp,
            false_positive=fp,
            true_negative=tn,
            false_negative=fn,
            metrics=[
                MetricComparison(
                    metric=name,
                    reference_value=float(getattr(reference, name)),
                    current_value=current[name],
                    delta=current[name] - float(getattr(reference, name)),
                    higher_is_better=name in {"roc_auc", "pr_auc", "accuracy"},
                )
                for name in ("roc_auc", "pr_auc", "brier_score", "log_loss", "accuracy")
            ],
        )
