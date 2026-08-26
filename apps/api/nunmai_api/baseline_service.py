"""Deterministic retained logistic baseline over immutable prepared evidence."""

from collections.abc import Callable
from datetime import UTC, datetime
import hashlib
import json
import math

import numpy as np
import pyarrow as pa
import pyarrow.parquet as parquet

from nunmai_adapters.artifacts import ArtifactConflictError, ArtifactStore, ArtifactStoreError
from nunmai_adapters.tracking import ExperimentTracker, LocalEvidenceExperimentTracker
from nunmai_api.preparation_service import validate_prepared_artifacts
from nunmai_contracts.baseline import (
    BaselineAlgorithm,
    BaselineExperimentManifest,
    BinaryClassificationMetrics,
    LogisticHyperparameters,
    experiment_artifact_prefix,
    model_artifact_prefix,
)
from nunmai_contracts.identifiers import idempotent_id
from nunmai_contracts.pipeline_plan import TaskType
from nunmai_contracts.prediction_design import (
    PredictionDesignReview,
    authorize_prediction_design_execution,
)
from nunmai_contracts.prepared_dataset import (
    PreparedArtifact,
    PreparedDatasetManifest,
    PreparedPartition,
    PreparedPartitionKind,
)
from nunmai_contracts.source_snapshot import contract_fingerprint


SERVICE_ACTOR_ID = "svc_00000000-0000-4000-8000-000000000003"
MAX_MATRIX_CELLS = 50_000_000


def _utc_now() -> datetime:
    return datetime.now(UTC)


class BaselineTrainingError(ValueError):
    def __init__(self, blockers: list[str]) -> None:
        self.blockers = sorted(set(blockers))
        super().__init__("; ".join(self.blockers))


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


def _stable_scalar(value: object) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )


def _sigmoid(logits: np.ndarray) -> np.ndarray:
    clipped = np.clip(logits, -35.0, 35.0)
    return 1.0 / (1.0 + np.exp(-clipped))


def _logistic_loss(
    features: np.ndarray,
    target: np.ndarray,
    parameters: np.ndarray,
    l2_regularization: float,
) -> float:
    probabilities = np.clip(
        _sigmoid(features @ parameters[1:] + parameters[0]),
        1e-15,
        1.0 - 1e-15,
    )
    cross_entropy = -np.mean(
        target * np.log(probabilities) + (1.0 - target) * np.log(1.0 - probabilities)
    )
    return float(cross_entropy + 0.5 * l2_regularization * np.sum(parameters[1:] ** 2))


def _fit_logistic(
    features: np.ndarray,
    target: np.ndarray,
    random_seed: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, LogisticHyperparameters, bool, int, float]:
    means = features.mean(axis=0, dtype=np.float64)
    scales = features.std(axis=0, dtype=np.float64)
    scales = np.where(scales < 1e-12, 1.0, scales)
    standardized = (features - means) / scales
    row_count, feature_count = standardized.shape
    batch_size = min(4096, row_count)
    max_epochs = 300 if row_count <= 5_000 else 50
    hyperparameters = LogisticHyperparameters(
        learning_rate=0.03,
        l2_regularization=0.001,
        batch_size=batch_size,
        max_epochs=max_epochs,
        tolerance=1e-9,
        random_seed=random_seed,
    )
    prevalence = float(np.mean(target))
    parameters = np.zeros(feature_count + 1, dtype=np.float64)
    parameters[0] = math.log(prevalence / (1.0 - prevalence))
    first_moment = np.zeros_like(parameters)
    second_moment = np.zeros_like(parameters)
    step = 0
    previous_loss = math.inf
    stable_epochs = 0
    converged = False
    rng = np.random.default_rng(random_seed)
    final_loss = math.inf
    completed_epochs = 0
    for epoch in range(1, max_epochs + 1):
        order = rng.permutation(row_count)
        for start in range(0, row_count, batch_size):
            batch = order[start : start + batch_size]
            batch_features = standardized[batch]
            batch_target = target[batch]
            probabilities = _sigmoid(
                batch_features @ parameters[1:] + parameters[0]
            )
            residual = probabilities - batch_target
            gradient = np.empty_like(parameters)
            gradient[0] = float(np.mean(residual))
            gradient[1:] = (
                batch_features.T @ residual / len(batch)
                + hyperparameters.l2_regularization * parameters[1:]
            )
            step += 1
            first_moment = 0.9 * first_moment + 0.1 * gradient
            second_moment = 0.999 * second_moment + 0.001 * (gradient * gradient)
            corrected_first = first_moment / (1.0 - 0.9**step)
            corrected_second = second_moment / (1.0 - 0.999**step)
            parameters -= hyperparameters.learning_rate * corrected_first / (
                np.sqrt(corrected_second) + 1e-8
            )
        final_loss = _logistic_loss(
            standardized,
            target,
            parameters,
            hyperparameters.l2_regularization,
        )
        completed_epochs = epoch
        if math.isfinite(previous_loss) and abs(
            previous_loss - final_loss
        ) <= hyperparameters.tolerance * max(1.0, abs(previous_loss)):
            stable_epochs += 1
            if stable_epochs >= 5:
                converged = True
                break
        else:
            stable_epochs = 0
        previous_loss = final_loss
    if not np.all(np.isfinite(parameters)) or not math.isfinite(final_loss):
        raise BaselineTrainingError(["baseline_optimization_is_not_finite"])
    return (
        parameters,
        means,
        scales,
        hyperparameters,
        converged,
        completed_epochs,
        final_loss,
    )


def _roc_auc(target: np.ndarray, probabilities: np.ndarray) -> float:
    order = np.argsort(probabilities, kind="stable")
    sorted_probabilities = probabilities[order]
    ranks = np.empty(len(target), dtype=np.float64)
    start = 0
    while start < len(target):
        end = start + 1
        while (
            end < len(target)
            and sorted_probabilities[end] == sorted_probabilities[start]
        ):
            end += 1
        ranks[order[start:end]] = (start + 1 + end) / 2.0
        start = end
    positives = int(np.sum(target))
    negatives = len(target) - positives
    rank_sum = float(np.sum(ranks[target == 1.0]))
    return (rank_sum - positives * (positives + 1) / 2.0) / (
        positives * negatives
    )


def _average_precision(target: np.ndarray, probabilities: np.ndarray) -> float:
    order = np.argsort(-probabilities, kind="stable")
    sorted_target = target[order]
    sorted_probabilities = probabilities[order]
    positive_total = float(np.sum(target))
    true_positive = 0.0
    false_positive = 0.0
    previous_recall = 0.0
    score = 0.0
    start = 0
    while start < len(target):
        end = start + 1
        while (
            end < len(target)
            and sorted_probabilities[end] == sorted_probabilities[start]
        ):
            end += 1
        true_positive += float(np.sum(sorted_target[start:end]))
        false_positive += (end - start) - float(np.sum(sorted_target[start:end]))
        recall = true_positive / positive_total
        precision = true_positive / (true_positive + false_positive)
        score += (recall - previous_recall) * precision
        previous_recall = recall
        start = end
    return score


def _confusion(
    target: np.ndarray,
    probabilities: np.ndarray,
    threshold: float,
) -> tuple[int, int, int, int]:
    predicted = probabilities >= threshold
    positive = target == 1.0
    true_positive = int(np.sum(predicted & positive))
    false_positive = int(np.sum(predicted & ~positive))
    true_negative = int(np.sum(~predicted & ~positive))
    false_negative = int(np.sum(~predicted & positive))
    return true_positive, false_positive, true_negative, false_negative


def _select_threshold(
    target: np.ndarray,
    probabilities: np.ndarray,
    false_positive_cost: float,
    false_negative_cost: float,
) -> float:
    candidates = sorted({0.0, 0.5, 1.0, *(float(item) for item in probabilities)})
    best: tuple[float, float, float, float] | None = None
    selected = 0.5
    for threshold in candidates:
        tp, fp, tn, fn = _confusion(target, probabilities, threshold)
        sensitivity = tp / (tp + fn)
        specificity = tn / (tn + fp)
        cost = fp * false_positive_cost + fn * false_negative_cost
        ranking = (cost, -(sensitivity + specificity) / 2.0, abs(threshold - 0.5), threshold)
        if best is None or ranking < best:
            best = ranking
            selected = threshold
    return selected


def _metrics(
    partition: PreparedPartitionKind,
    target: np.ndarray,
    probabilities: np.ndarray,
    threshold: float,
    false_positive_cost: float,
    false_negative_cost: float,
) -> BinaryClassificationMetrics:
    clipped = np.clip(probabilities, 1e-15, 1.0 - 1e-15)
    tp, fp, tn, fn = _confusion(target, probabilities, threshold)
    return BinaryClassificationMetrics(
        partition=partition,
        row_count=len(target),
        positive_count=int(np.sum(target)),
        negative_count=len(target) - int(np.sum(target)),
        threshold=threshold,
        roc_auc=_roc_auc(target, probabilities),
        pr_auc=_average_precision(target, probabilities),
        brier_score=float(np.mean((probabilities - target) ** 2)),
        log_loss=float(
            -np.mean(target * np.log(clipped) + (1.0 - target) * np.log(1.0 - clipped))
        ),
        accuracy=(tp + tn) / len(target),
        true_positive=tp,
        false_positive=fp,
        true_negative=tn,
        false_negative=fn,
        business_cost=fp * false_positive_cost + fn * false_negative_cost,
    )


def _read_partition(
    artifact_store: ArtifactStore,
    partition: PreparedPartition,
    manifest: PreparedDatasetManifest,
    positive_class: object,
) -> tuple[np.ndarray, np.ndarray]:
    try:
        content = artifact_store.read_bytes(partition.uri)
    except ArtifactStoreError as exc:
        raise BaselineTrainingError(["prepared_partition_missing"]) from exc
    if (
        len(content) != partition.byte_size
        or hashlib.sha256(content).hexdigest() != partition.sha256
    ):
        raise BaselineTrainingError(["prepared_partition_fingerprint_mismatch"])
    try:
        table = parquet.read_table(pa.BufferReader(content))
    except (pa.ArrowInvalid, pa.ArrowNotImplementedError) as exc:
        raise BaselineTrainingError(["prepared_partition_is_invalid_parquet"]) from exc
    required = {manifest.target_column, *manifest.feature_columns}
    if not required.issubset(table.column_names) or table.num_rows != partition.row_count:
        raise BaselineTrainingError(["prepared_partition_schema_mismatch"])
    if table.num_rows * len(manifest.feature_columns) > MAX_MATRIX_CELLS:
        raise BaselineTrainingError(["baseline_matrix_exceeds_local_limit"])
    try:
        features = np.column_stack(
            [
                np.asarray(table.column(name).to_numpy(zero_copy_only=False), dtype=np.float64)
                for name in manifest.feature_columns
            ]
        )
    except (TypeError, ValueError) as exc:
        raise BaselineTrainingError(["prepared_features_are_not_numeric"]) from exc
    if features.shape != (table.num_rows, len(manifest.feature_columns)):
        raise BaselineTrainingError(["prepared_feature_shape_mismatch"])
    if not np.all(np.isfinite(features)):
        raise BaselineTrainingError(["prepared_features_are_not_finite"])
    positive_key = _stable_scalar(positive_class)
    target_values = table.column(manifest.target_column).to_pylist()
    if any(value is None for value in target_values):
        raise BaselineTrainingError(["prepared_target_has_nulls"])
    target = np.asarray(
        [1.0 if _stable_scalar(value) == positive_key else 0.0 for value in target_values],
        dtype=np.float64,
    )
    if int(np.sum(target)) != partition.positive_count:
        raise BaselineTrainingError(["prepared_partition_class_count_mismatch"])
    return features, target


def validate_baseline_artifacts(
    artifact_store: ArtifactStore,
    manifest: BaselineExperimentManifest,
) -> None:
    for artifact in (
        manifest.model_artifact,
        manifest.signature_artifact,
        manifest.metrics_artifact,
    ):
        try:
            content = artifact_store.read_bytes(artifact.uri)
        except ArtifactStoreError as exc:
            raise BaselineTrainingError(["baseline_artifact_missing"]) from exc
        if (
            len(content) != artifact.byte_size
            or hashlib.sha256(content).hexdigest() != artifact.sha256
        ):
            raise BaselineTrainingError(["baseline_artifact_fingerprint_mismatch"])


class LogisticBaselineService:
    version = "nunmai-logistic-baseline-v1"

    def __init__(
        self,
        artifact_store: ArtifactStore,
        *,
        tracker: ExperimentTracker | None = None,
        clock: Callable[[], datetime] = _utc_now,
        created_by: str = SERVICE_ACTOR_ID,
        code_image_digest: str | None = None,
    ) -> None:
        self.artifact_store = artifact_store
        self.tracker = tracker or LocalEvidenceExperimentTracker(artifact_store)
        self.clock = clock
        self.created_by = created_by
        runtime = f"{self.version}|numpy:{np.__version__}|pyarrow:{pa.__version__}"
        self.code_image_digest = code_image_digest or (
            "sha256:" + hashlib.sha256(runtime.encode("utf-8")).hexdigest()
        )

    def execute(
        self,
        *,
        review: PredictionDesignReview,
        prepared: PreparedDatasetManifest,
        authorized_at: datetime,
        retained: BaselineExperimentManifest | None = None,
    ) -> BaselineExperimentManifest:
        plan = authorize_prediction_design_execution(review, authorized_at)
        if (
            plan.objective.task_type != TaskType.BINARY_CLASSIFICATION
            or plan.training.baseline != BaselineAlgorithm.LOGISTIC
        ):
            raise BaselineTrainingError(["unsupported_baseline_algorithm"])
        prepared_sha256 = contract_fingerprint(prepared)
        if (
            prepared.organization_id != plan.organization_id
            or prepared.project_id != plan.project_id
            or prepared.plan_id != plan.plan_id
            or prepared.plan_sha256 != review.proposal.plan_sha256
            or prepared.approval_id != review.proposal.approval_request.approval_id
            or prepared.approval_decision_ids
            != [item.decision_id for item in review.decisions]
            or prepared.approval_decision_sha256s
            != [contract_fingerprint(item) for item in review.decisions]
        ):
            raise BaselineTrainingError(["prepared_evidence_does_not_match_approval"])
        try:
            stored_prepared = PreparedDatasetManifest.model_validate_json(
                self.artifact_store.read_bytes(prepared.manifest_uri)
            )
        except (ArtifactStoreError, ValueError) as exc:
            raise BaselineTrainingError(["prepared_manifest_is_unavailable"]) from exc
        if stored_prepared != prepared:
            raise BaselineTrainingError(["prepared_manifest_evidence_mismatch"])
        try:
            validate_prepared_artifacts(self.artifact_store, prepared)
        except ValueError as exc:
            raise BaselineTrainingError(["prepared_artifact_validation_failed"]) from exc

        experiment_id = idempotent_id("exp", prepared.preparation_run_id, self.version)
        training_run_id = idempotent_id("run", experiment_id, "train")
        model_version_id = idempotent_id("mdl", experiment_id, "baseline")
        experiment_prefix = experiment_artifact_prefix(
            plan.organization_id,
            plan.project_id,
            experiment_id,
        )
        model_prefix = model_artifact_prefix(
            plan.organization_id,
            plan.project_id,
            model_version_id,
        )
        manifest_uri = f"{experiment_prefix}manifest.json"
        if retained is not None:
            if (
                retained.experiment_id != experiment_id
                or retained.training_run_id != training_run_id
                or retained.model_version_id != model_version_id
                or retained.preparation_run_id != prepared.preparation_run_id
                or retained.prepared_manifest_sha256 != prepared_sha256
                or retained.plan_sha256 != review.proposal.plan_sha256
                or retained.manifest_uri != manifest_uri
            ):
                raise BaselineTrainingError(["retained_baseline_evidence_mismatch"])
            tracked = self.tracker.get_experiment(manifest_uri)
            if tracked is None:
                raise BaselineTrainingError(["retained_baseline_manifest_missing"])
            if tracked != retained:
                raise BaselineTrainingError(["retained_baseline_tracking_mismatch"])
            validate_baseline_artifacts(self.artifact_store, retained)
            return retained
        existing = self.tracker.get_experiment(manifest_uri)
        if existing is not None:
            if (
                existing.preparation_run_id != prepared.preparation_run_id
                or existing.prepared_manifest_sha256 != prepared_sha256
                or existing.plan_sha256 != review.proposal.plan_sha256
            ):
                raise BaselineTrainingError(["existing_baseline_evidence_mismatch"])
            validate_baseline_artifacts(self.artifact_store, existing)
            return existing

        partitions = {item.kind: item for item in prepared.partitions}
        matrices: dict[PreparedPartitionKind, tuple[np.ndarray, np.ndarray]] = {}
        for kind in PreparedPartitionKind:
            matrices[kind] = _read_partition(
                self.artifact_store,
                partitions[kind],
                prepared,
                plan.objective.positive_class,
            )
        train_features, train_target = matrices[PreparedPartitionKind.TRAIN]
        (
            parameters,
            means,
            scales,
            hyperparameters,
            converged,
            completed_epochs,
            final_loss,
        ) = _fit_logistic(train_features, train_target, plan.split.random_seed)

        probabilities: dict[PreparedPartitionKind, np.ndarray] = {}
        for kind, (features, _) in matrices.items():
            standardized = (features - means) / scales
            probabilities[kind] = _sigmoid(
                standardized @ parameters[1:] + parameters[0]
            )
        false_positive_cost = float(
            plan.objective.business_cost.get("false_positive", 1.0)
        )
        false_negative_cost = float(
            plan.objective.business_cost.get("false_negative", 1.0)
        )
        validation_target = matrices[PreparedPartitionKind.VALIDATION][1]
        selected_threshold = _select_threshold(
            validation_target,
            probabilities[PreparedPartitionKind.VALIDATION],
            false_positive_cost,
            false_negative_cost,
        )
        metrics = [
            _metrics(
                kind,
                matrices[kind][1],
                probabilities[kind],
                selected_threshold,
                false_positive_cost,
                false_negative_cost,
            )
            for kind in PreparedPartitionKind
        ]

        model_payload = {
            "schema_version": "1.0.0",
            "algorithm": BaselineAlgorithm.LOGISTIC,
            "trainer_version": self.version,
            "model_version_id": model_version_id,
            "plan_id": plan.plan_id,
            "preparation_run_id": prepared.preparation_run_id,
            "prepared_manifest_sha256": prepared_sha256,
            "feature_columns": prepared.feature_columns,
            "standardization_means": [float(item) for item in means],
            "standardization_scales": [float(item) for item in scales],
            "intercept": float(parameters[0]),
            "coefficients": [float(item) for item in parameters[1:]],
            "selected_threshold": selected_threshold,
            "positive_class": plan.objective.positive_class,
        }
        signature_payload = {
            "schema_version": "1.0.0",
            "model_version_id": model_version_id,
            "inputs": [
                {"name": name, "type": "float64", "required": True}
                for name in prepared.feature_columns
            ],
            "outputs": [
                {"name": "positive_probability", "type": "float64"},
                {"name": "predicted_positive", "type": "boolean"},
            ],
            "target_column": prepared.target_column,
            "positive_class": plan.objective.positive_class,
        }
        metrics_payload = {
            "schema_version": "1.0.0",
            "experiment_id": experiment_id,
            "threshold_selection_partition": "validation",
            "selected_threshold": selected_threshold,
            "false_positive_cost": false_positive_cost,
            "false_negative_cost": false_negative_cost,
            "metrics": [item.model_dump(mode="json") for item in metrics],
            "completed_epochs": completed_epochs,
            "converged": converged,
            "final_training_loss": final_loss,
        }

        def store_json(uri: str, payload: object) -> PreparedArtifact:
            stored = self.artifact_store.put_immutable(uri, _json_bytes(payload))
            return PreparedArtifact(
                uri=stored.uri,
                media_type="application/json",
                byte_size=stored.byte_size,
                sha256=stored.sha256,
            )

        model_artifact = store_json(f"{model_prefix}model.json", model_payload)
        signature_artifact = store_json(
            f"{model_prefix}signature.json",
            signature_payload,
        )
        metrics_artifact = store_json(
            f"{experiment_prefix}metrics.json",
            metrics_payload,
        )
        created_at = max(self.clock(), authorized_at)
        manifest = BaselineExperimentManifest(
            experiment_id=experiment_id,
            training_run_id=training_run_id,
            model_version_id=model_version_id,
            organization_id=plan.organization_id,
            project_id=plan.project_id,
            plan_id=plan.plan_id,
            preparation_run_id=prepared.preparation_run_id,
            prepared_manifest_sha256=prepared_sha256,
            plan_sha256=review.proposal.plan_sha256,
            partition_sha256s={item.kind: item.sha256 for item in prepared.partitions},
            trainer_version=self.version,
            hyperparameters=hyperparameters,
            converged=converged,
            completed_epochs=completed_epochs,
            final_training_loss=final_loss,
            selected_threshold=selected_threshold,
            metrics=metrics,
            model_artifact=model_artifact,
            signature_artifact=signature_artifact,
            metrics_artifact=metrics_artifact,
            manifest_uri=manifest_uri,
            code_image_digest=self.code_image_digest,
            authorized_at=authorized_at,
            created_at=created_at,
            created_by=self.created_by,
        )
        try:
            return self.tracker.publish_experiment(manifest)
        except ArtifactConflictError:
            existing = self.tracker.get_experiment(manifest_uri)
            if (
                existing is None
                or existing.preparation_run_id != prepared.preparation_run_id
                or existing.prepared_manifest_sha256 != prepared_sha256
                or existing.plan_sha256 != review.proposal.plan_sha256
            ):
                raise BaselineTrainingError(["existing_baseline_evidence_mismatch"])
            validate_baseline_artifacts(self.artifact_store, existing)
            return existing
