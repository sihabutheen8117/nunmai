"""Bounded retraining and incumbent/challenger shared-window comparison."""

from collections.abc import Callable
import csv
from datetime import UTC, datetime
import hashlib
from io import BytesIO, StringIO
import json

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from nunmai_adapters.artifacts import ArtifactStore, ArtifactStoreError
from nunmai_adapters.autogluon_candidate import CandidateRuntimeError, CandidateTrainer
from nunmai_adapters.batch_prediction import _coerce_csv_rows
from nunmai_adapters.inference_transformer import transform_rows
from nunmai_api.baseline_service import (
    SERVICE_ACTOR_ID,
    _average_precision,
    _confusion,
    _read_partition,
    _roc_auc,
    _select_threshold,
)
from nunmai_api.batch_prediction_service import validate_batch_prediction_artifacts
from nunmai_api.candidate_service import validate_candidate_artifacts
from nunmai_api.model_package_service import validate_model_package_artifacts
from nunmai_api.monitoring_service import (
    LABEL_COLUMNS,
    validate_label_artifacts,
    validate_monitoring_artifacts,
)
from nunmai_api.preparation_service import validate_prepared_artifacts
from nunmai_contracts.candidate import (
    CandidateFeatureImportance,
    CandidateResourceBudget,
    CandidateResourceUsage,
)
from nunmai_contracts.governance import ActorRole, ApprovalStatus, contract_fingerprint
from nunmai_contracts.batch_prediction import BATCH_OUTPUT_COLUMNS, BatchPredictionManifest
from nunmai_contracts.identifiers import idempotent_id
from nunmai_contracts.model_package import ModelPackageManifest
from nunmai_contracts.monitoring import DelayedLabelBatchManifest, MonitoringReportManifest
from nunmai_contracts.pipeline_plan import PipelinePlan, TaskType
from nunmai_contracts.prepared_dataset import PreparedDatasetManifest, PreparedPartitionKind
from nunmai_contracts.retraining_execution import (
    RetrainingCandidateComparisonManifest,
    RetrainingComparisonArtifact,
    RetrainingComparisonOutcome,
    RetrainingExecutionAuthorization,
    RetrainingExecutionRequest,
    SharedWindowModelMetrics,
    retraining_comparison_artifact_prefix,
)
from nunmai_contracts.retraining_review import RetrainingProposalReview


def _utc_now() -> datetime:
    return datetime.now(UTC)


class RetrainingExecutionError(ValueError):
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


def _matches(content: bytes, artifact: RetrainingComparisonArtifact) -> bool:
    return (
        len(content) == artifact.byte_size
        and hashlib.sha256(content).hexdigest() == artifact.sha256
    )


def validate_retraining_comparison_artifacts(
    artifact_store: ArtifactStore,
    manifest: RetrainingCandidateComparisonManifest,
) -> None:
    try:
        model = artifact_store.read_bytes(manifest.challenger_model_artifact.uri)
        shared = artifact_store.read_bytes(manifest.shared_window_artifact.uri)
        retained = RetrainingCandidateComparisonManifest.model_validate_json(
            artifact_store.read_bytes(manifest.manifest_uri)
        )
        table = pq.read_table(pa.BufferReader(shared))
    except (ArtifactStoreError, ValueError, pa.ArrowException, OSError) as exc:
        raise RetrainingExecutionError(["retraining_comparison_artifact_invalid"]) from exc
    if (
        retained != manifest
        or not _matches(model, manifest.challenger_model_artifact)
        or not _matches(shared, manifest.shared_window_artifact)
        or table.column_names
        != [
            "prediction_id",
            "incumbent_probability",
            "challenger_probability",
            "observed_label",
        ]
        or table.num_rows != manifest.incumbent_metrics.row_count
    ):
        raise RetrainingExecutionError(["retraining_comparison_artifact_mismatch"])


class RetrainingExecutionService:
    version = "retraining-shared-window-v1"

    def __init__(
        self,
        artifact_store: ArtifactStore,
        trainer: CandidateTrainer,
        *,
        clock: Callable[[], datetime] = _utc_now,
        created_by: str = SERVICE_ACTOR_ID,
        cpu_count: int = 2,
        memory_limit_gb: float = 4.0,
        gpu_count: int = 0,
        max_time_limit_seconds: int = 3600,
        max_estimated_cost_usd: float = 5.0,
        cpu_hour_usd: float = 0.05,
        gpu_hour_usd: float = 1.0,
        allowed_model_types: list[str] | None = None,
    ) -> None:
        self.artifact_store = artifact_store
        self.trainer = trainer
        self.clock = clock
        self.created_by = created_by
        self.cpu_count = cpu_count
        self.memory_limit_gb = memory_limit_gb
        self.gpu_count = gpu_count
        self.max_time_limit_seconds = max_time_limit_seconds
        self.max_estimated_cost_usd = max_estimated_cost_usd
        self.cpu_hour_usd = cpu_hour_usd
        self.gpu_hour_usd = gpu_hour_usd
        self.allowed_model_types = allowed_model_types or ["GBM", "CAT", "XGB"]

    def execute(
        self,
        *,
        review: RetrainingProposalReview,
        request: RetrainingExecutionRequest,
        plan: PipelinePlan,
        prepared: PreparedDatasetManifest,
        package: ModelPackageManifest,
        prediction: BatchPredictionManifest,
        report: MonitoringReportManifest,
        label_batches: list[DelayedLabelBatchManifest],
        requested_by: str,
        requested_at: datetime,
        correlation_id: str,
        idempotency_key: str,
        retained: RetrainingCandidateComparisonManifest | None = None,
    ) -> RetrainingCandidateComparisonManifest:
        proposal = review.alert_evaluation.retraining_proposal
        requirements = review.comparison_requirements
        if proposal is None:
            raise RetrainingExecutionError(["retraining_proposal_missing"])
        comparison_id = idempotent_id("rtc", proposal.proposal_id, self.version)
        challenger_id = idempotent_id("chl", comparison_id, "challenger")
        execution_run_id = idempotent_id("run", comparison_id, "execute")
        authorization_id = idempotent_id("rta", comparison_id, "authorized")
        prefix = retraining_comparison_artifact_prefix(
            proposal.organization_id,
            proposal.project_id,
            proposal.proposal_id,
            comparison_id,
        )
        manifest_uri = f"{prefix}manifest.json"
        if retained is not None:
            self._validate_retry(
                retained,
                request=request,
                requested_by=requested_by,
                idempotency_key=idempotency_key,
                comparison_id=comparison_id,
            )
            validate_retraining_comparison_artifacts(self.artifact_store, retained)
            return retained
        if self.artifact_store.exists(manifest_uri):
            try:
                existing = RetrainingCandidateComparisonManifest.model_validate_json(
                    self.artifact_store.read_bytes(manifest_uri)
                )
            except (ArtifactStoreError, ValueError) as exc:
                raise RetrainingExecutionError(
                    ["retraining_comparison_manifest_invalid"]
                ) from exc
            self._validate_retry(
                existing,
                request=request,
                requested_by=requested_by,
                idempotency_key=idempotency_key,
                comparison_id=comparison_id,
            )
            validate_retraining_comparison_artifacts(self.artifact_store, existing)
            return existing

        self._validate_authority(
            review=review,
            request=request,
            requested_by=requested_by,
            requested_at=requested_at,
        )
        ordered_labels = sorted(
            label_batches,
            key=lambda item: (item.sequence_number, item.label_batch_id),
        )
        self._validate_lineage(
            review=review,
            plan=plan,
            prepared=prepared,
            package=package,
            prediction=prediction,
            report=report,
            label_batches=ordered_labels,
        )
        try:
            validate_prepared_artifacts(self.artifact_store, prepared)
            validate_candidate_artifacts(self.artifact_store, package.candidate)
            validate_model_package_artifacts(self.artifact_store, package)
            validate_batch_prediction_artifacts(self.artifact_store, prediction)
            validate_monitoring_artifacts(self.artifact_store, report)
            for item in ordered_labels:
                validate_label_artifacts(self.artifact_store, item)
        except ValueError as exc:
            raise RetrainingExecutionError(
                ["retraining_input_artifact_invalid"]
            ) from exc

        decisions = sorted(review.decisions, key=lambda item: item.decision_id)
        authorization = RetrainingExecutionAuthorization(
            authorization_id=authorization_id,
            execution_run_id=execution_run_id,
            organization_id=proposal.organization_id,
            project_id=proposal.project_id,
            proposal_id=proposal.proposal_id,
            proposal_sha256=contract_fingerprint(proposal),
            comparison_plan_id=requirements.comparison_plan_id,
            comparison_requirements_sha256=contract_fingerprint(requirements),
            approval_id=proposal.approval_request.approval_id,
            approval_request_sha256=proposal.approval_request_sha256,
            approval_decision_ids=[item.decision_id for item in decisions],
            approval_decision_sha256s=[
                contract_fingerprint(item) for item in decisions
            ],
            plan_id=plan.plan_id,
            plan_sha256=contract_fingerprint(plan),
            preparation_run_id=prepared.preparation_run_id,
            prepared_manifest_sha256=contract_fingerprint(prepared),
            comparison_window_id=report.monitoring_report_id,
            comparison_window_sha256=contract_fingerprint(report),
            prediction_batch_job_id=prediction.batch_job_id,
            prediction_manifest_sha256=contract_fingerprint(prediction),
            incumbent_deployment_id=package.deployment_id,
            incumbent_model_version_id=package.model_version_id,
            incumbent_package_sha256=contract_fingerprint(package),
            label_batch_ids=[item.label_batch_id for item in ordered_labels],
            label_manifest_sha256s=[
                contract_fingerprint(item) for item in ordered_labels
            ],
            requested_by=requested_by,
            actor_roles=request.actor_roles,
            rationale=request.rationale,
            requested_at=requested_at,
            correlation_id=correlation_id,
            idempotency_key=idempotency_key,
        )

        current_features, prediction_ids, incumbent_probabilities, target = (
            self._shared_window(
                prediction=prediction,
                package=package,
                prepared=prepared,
                label_batches=ordered_labels,
            )
        )
        partitions = {item.kind: item for item in prepared.partitions}
        try:
            train_features, train_target = _read_partition(
                self.artifact_store,
                partitions[PreparedPartitionKind.TRAIN],
                prepared,
                plan.objective.positive_class,
            )
            validation_features, validation_target = _read_partition(
                self.artifact_store,
                partitions[PreparedPartitionKind.VALIDATION],
                prepared,
                plan.objective.positive_class,
            )
        except ValueError as exc:
            raise RetrainingExecutionError(
                ["retraining_preparation_evidence_invalid"]
            ) from exc
        budget = CandidateResourceBudget(
            time_limit_seconds=min(
                plan.training.time_budget_seconds,
                self.max_time_limit_seconds,
            ),
            cpu_count=self.cpu_count,
            memory_limit_gb=self.memory_limit_gb,
            gpu_count=self.gpu_count,
            candidate_limit=len(self.allowed_model_types) + 1,
            max_estimated_cost_usd=self.max_estimated_cost_usd,
            cpu_hour_cost_usd=self.cpu_hour_usd,
            gpu_hour_cost_usd=self.gpu_hour_usd,
        )
        session = None
        try:
            session = self.trainer.fit_select(
                feature_names=prepared.feature_columns,
                train_features=train_features,
                train_target=train_target,
                validation_features=validation_features,
                validation_target=validation_target,
                random_seed=plan.split.random_seed,
                budget=budget,
                allowed_model_types=self.allowed_model_types,
            )
            validation_probabilities = np.asarray(
                session.predict_positive(validation_features),
                dtype=np.float64,
            ).reshape(-1)
            challenger_probabilities = np.asarray(
                session.predict_positive(current_features),
                dtype=np.float64,
            ).reshape(-1)
            model_bundle = session.export_model_bundle()
            engine_version = session.engine_version
            selected_model_name = session.selected_model_name
            selected_model_type = session.selected_model_type
            duration_seconds = session.training_duration_seconds
            latency_ms = session.validation_inference_latency_ms_per_row
            runtime_leaderboard = session.leaderboard
            runtime_importance = session.feature_importance
        except CandidateRuntimeError as exc:
            raise RetrainingExecutionError([exc.code]) from exc
        finally:
            if session is not None:
                session.close()
        if (
            validation_probabilities.shape != validation_target.shape
            or challenger_probabilities.shape != target.shape
            or not np.all(np.isfinite(validation_probabilities))
            or not np.all(np.isfinite(challenger_probabilities))
            or np.any(validation_probabilities < 0)
            or np.any(validation_probabilities > 1)
            or np.any(challenger_probabilities < 0)
            or np.any(challenger_probabilities > 1)
            or not model_bundle
            or not runtime_leaderboard
            or len(runtime_leaderboard) > budget.candidate_limit
            or not runtime_importance
        ):
            raise RetrainingExecutionError(["retraining_runtime_evidence_invalid"])

        false_positive_cost = float(
            plan.objective.business_cost.get("false_positive", 1.0)
        )
        false_negative_cost = float(
            plan.objective.business_cost.get("false_negative", 1.0)
        )
        selected_threshold = _select_threshold(
            validation_target,
            validation_probabilities,
            false_positive_cost,
            false_negative_cost,
        )
        incumbent_metrics = self._metrics(
            target,
            incumbent_probabilities,
            package.signature.selected_threshold,
            false_positive_cost,
            false_negative_cost,
        )
        challenger_metrics = self._metrics(
            target,
            challenger_probabilities,
            selected_threshold,
            false_positive_cost,
            false_negative_cost,
        )
        improvement = challenger_metrics.roc_auc - incumbent_metrics.roc_auc
        primary_passed = improvement >= requirements.required_materiality_threshold
        calibration_passed = (
            challenger_metrics.brier_score <= incumbent_metrics.brier_score
        )
        latency_passed = latency_ms <= requirements.maximum_inference_latency_ms
        feature_importance = [
            CandidateFeatureImportance(feature=name, importance=value)
            for name, value in sorted(
                runtime_importance,
                key=lambda item: (-abs(item[1]), item[0]),
            )
        ]
        explanation_passed = bool(feature_importance)
        estimated_cost = duration_seconds / 3600.0 * (
            budget.cpu_count * budget.cpu_hour_cost_usd
            + budget.gpu_count * budget.gpu_hour_cost_usd
        )
        cost_adhered = estimated_cost <= budget.max_estimated_cost_usd
        resource_usage = CandidateResourceUsage(
            training_duration_seconds=duration_seconds,
            validation_inference_latency_ms_per_row=latency_ms,
            trained_model_count=len(runtime_leaderboard),
            estimated_cost_usd=estimated_cost,
            cost_budget_adhered=cost_adhered,
            budget_adhered=(
                duration_seconds <= budget.time_limit_seconds and cost_adhered
            ),
        )
        reasons: list[str] = []
        if requirements.requires_baseline_improvement and not primary_passed:
            reasons.append("shared_window_materiality_not_met")
        if requirements.requires_calibration and not calibration_passed:
            reasons.append("shared_window_calibration_not_met")
        if not latency_passed:
            reasons.append("inference_latency_limit_exceeded")
        if requirements.requires_explanations and not explanation_passed:
            reasons.append("explanation_evidence_missing")
        if not resource_usage.budget_adhered:
            reasons.append("training_budget_exceeded")
        if not reasons:
            reasons.append("all_shared_window_gates_passed")
        outcome = (
            RetrainingComparisonOutcome.COMPARISON_PASSED
            if reasons == ["all_shared_window_gates_passed"]
            else RetrainingComparisonOutcome.NO_GO
        )

        model_stored = self.artifact_store.put_immutable(
            f"{prefix}challenger-model.zip",
            model_bundle,
        )
        shared_bytes = self._shared_window_parquet(
            prediction_ids,
            incumbent_probabilities,
            challenger_probabilities,
            target,
        )
        shared_stored = self.artifact_store.put_immutable(
            f"{prefix}shared-window.parquet",
            shared_bytes,
        )
        created_at = max(self.clock(), requested_at)
        manifest = RetrainingCandidateComparisonManifest(
            comparison_id=comparison_id,
            challenger_id=challenger_id,
            execution_run_id=execution_run_id,
            organization_id=proposal.organization_id,
            project_id=proposal.project_id,
            proposal_id=proposal.proposal_id,
            authorization=authorization,
            authorization_sha256=contract_fingerprint(authorization),
            requirements=requirements,
            requirements_sha256=contract_fingerprint(requirements),
            plan_id=plan.plan_id,
            plan_sha256=contract_fingerprint(plan),
            preparation_run_id=prepared.preparation_run_id,
            prepared_manifest_sha256=contract_fingerprint(prepared),
            comparison_window_id=report.monitoring_report_id,
            comparison_window_sha256=contract_fingerprint(report),
            prediction_manifest_sha256=contract_fingerprint(prediction),
            incumbent_deployment_id=package.deployment_id,
            incumbent_model_version_id=package.model_version_id,
            incumbent_package_sha256=contract_fingerprint(package),
            engine_version=engine_version,
            selected_model_name=selected_model_name,
            selected_model_type=selected_model_type,
            random_seed=plan.split.random_seed,
            resource_budget=budget,
            resource_usage=resource_usage,
            selected_threshold=selected_threshold,
            feature_importance=feature_importance,
            incumbent_metrics=incumbent_metrics,
            challenger_metrics=challenger_metrics,
            absolute_improvement=improvement,
            required_materiality_threshold=(
                requirements.required_materiality_threshold
            ),
            primary_metric_passed=primary_passed,
            calibration_passed=calibration_passed,
            latency_passed=latency_passed,
            explanation_passed=explanation_passed,
            outcome=outcome,
            outcome_reasons=reasons,
            challenger_model_artifact=RetrainingComparisonArtifact(
                uri=model_stored.uri,
                media_type="application/zip",
                byte_size=model_stored.byte_size,
                sha256=model_stored.sha256,
            ),
            shared_window_artifact=RetrainingComparisonArtifact(
                uri=shared_stored.uri,
                media_type="application/vnd.apache.parquet",
                byte_size=shared_stored.byte_size,
                sha256=shared_stored.sha256,
            ),
            manifest_uri=manifest_uri,
            authorized_at=requested_at,
            created_at=created_at,
            created_by=self.created_by,
        )
        self.artifact_store.put_immutable(
            manifest_uri,
            _json_bytes(manifest.model_dump(mode="json")),
        )
        validate_retraining_comparison_artifacts(self.artifact_store, manifest)
        return manifest

    @staticmethod
    def _validate_authority(
        *,
        review: RetrainingProposalReview,
        request: RetrainingExecutionRequest,
        requested_by: str,
        requested_at: datetime,
    ) -> None:
        proposal = review.alert_evaluation.retraining_proposal
        assert proposal is not None
        decision_actors = {item.decided_by for item in review.decisions}
        if (
            review.approval_evaluation.status != ApprovalStatus.APPROVED
            or not review.candidate_comparison_requested
            or requested_at.tzinfo is None
            or not requested_by.startswith("usr_")
            or ActorRole.OPERATIONS_APPROVER not in request.actor_roles
        ):
            raise RetrainingExecutionError(["retraining_execution_not_authorized"])
        if requested_by == proposal.approval_request.requested_by:
            raise RetrainingExecutionError(["retraining_requester_cannot_authorize"])
        if requested_by in decision_actors:
            raise RetrainingExecutionError(["retraining_review_authorizer_must_be_distinct"])

    @staticmethod
    def _validate_lineage(
        *,
        review: RetrainingProposalReview,
        plan: PipelinePlan,
        prepared: PreparedDatasetManifest,
        package: ModelPackageManifest,
        prediction: BatchPredictionManifest,
        report: MonitoringReportManifest,
        label_batches: list[DelayedLabelBatchManifest],
    ) -> None:
        requirements = review.comparison_requirements
        if (
            plan.objective.task_type != TaskType.BINARY_CLASSIFICATION
            or "autogluon_tabular" not in plan.training.candidate_families
            or plan.training.primary_metric != "roc_auc"
            or contract_fingerprint(plan) != requirements.plan_sha256
            or prepared.organization_id != requirements.organization_id
            or prepared.project_id != requirements.project_id
            or prepared.plan_id != requirements.plan_id
            or package.preparation_run_id != prepared.preparation_run_id
            or package.prepared_manifest_sha256 != contract_fingerprint(prepared)
            or package.deployment_id != requirements.incumbent_deployment_id
            or package.model_version_id != requirements.incumbent_model_version_id
            or prediction.batch_job_id != report.batch_job_id
            or prediction.deployment_id != package.deployment_id
            or prediction.package_manifest_sha256 != contract_fingerprint(package)
            or report.monitoring_report_id != requirements.comparison_window_id
            or contract_fingerprint(report) != requirements.comparison_window_sha256
            or report.prediction_manifest_sha256 != contract_fingerprint(prediction)
            or report.prepared_manifest_sha256 != contract_fingerprint(prepared)
            or report.label_batch_ids != [item.label_batch_id for item in label_batches]
            or report.label_manifest_sha256s
            != [contract_fingerprint(item) for item in label_batches]
            or report.labeled_row_count < requirements.minimum_labeled_row_count
            or report.label_coverage < requirements.minimum_label_coverage
        ):
            raise RetrainingExecutionError(["retraining_comparison_lineage_mismatch"])

    def _shared_window(
        self,
        *,
        prediction: BatchPredictionManifest,
        package: ModelPackageManifest,
        prepared: PreparedDatasetManifest,
        label_batches: list[DelayedLabelBatchManifest],
    ) -> tuple[np.ndarray, list[str], np.ndarray, np.ndarray]:
        try:
            transformer_bytes = self.artifact_store.read_bytes(prepared.transformer.uri)
            input_bytes = self.artifact_store.read_bytes(prediction.input_artifact.uri)
            output_bytes = self.artifact_store.read_bytes(prediction.output_artifact.uri)
            transformer = json.loads(transformer_bytes)
            reader = csv.DictReader(StringIO(input_bytes.decode("utf-8-sig"), newline=""))
            rows = [
                {
                    name: row[name] if row[name] != "" else None
                    for name in package.serving_input_columns
                }
                for row in reader
            ]
            typed = _coerce_csv_rows(transformer, rows)
            all_features = transform_rows(
                transformer,
                typed,
                prepared.feature_columns,
            )
            output = pq.read_table(pa.BufferReader(output_bytes))
        except Exception as exc:
            raise RetrainingExecutionError(
                ["retraining_shared_window_invalid"]
            ) from exc
        if (
            hashlib.sha256(transformer_bytes).hexdigest() != prepared.transformer.sha256
            or output.column_names != BATCH_OUTPUT_COLUMNS
            or output.num_rows != prediction.output_artifact.row_count
            or all_features.shape
            != (prediction.output_artifact.row_count, len(prepared.feature_columns))
        ):
            raise RetrainingExecutionError(["retraining_shared_window_mismatch"])
        label_by_id: dict[str, bool] = {}
        for manifest in label_batches:
            try:
                table = pq.read_table(
                    pa.BufferReader(
                        self.artifact_store.read_bytes(manifest.label_artifact.uri)
                    )
                )
            except (ArtifactStoreError, pa.ArrowException) as exc:
                raise RetrainingExecutionError(
                    ["retraining_label_window_invalid"]
                ) from exc
            if table.column_names != LABEL_COLUMNS or table.num_rows != manifest.row_count:
                raise RetrainingExecutionError(["retraining_label_window_mismatch"])
            ids = table.column("prediction_id").to_pylist()
            values = table.column("observed_label").to_pylist()
            if len(set(ids)) != len(ids) or any(item in label_by_id for item in ids):
                raise RetrainingExecutionError(["retraining_label_window_overlap"])
            label_by_id.update(zip(ids, values, strict=True))
        all_ids = output.column("prediction_id").to_pylist()
        selected = [index for index, item in enumerate(all_ids) if item in label_by_id]
        selected_ids = [all_ids[index] for index in selected]
        target = np.asarray(
            [float(label_by_id[item]) for item in selected_ids],
            dtype=np.float64,
        )
        probabilities = np.asarray(
            output.column("positive_probability").to_numpy(zero_copy_only=False),
            dtype=np.float64,
        )[selected]
        if (
            len(selected) != len(label_by_id)
            or not np.any(target == 0)
            or not np.any(target == 1)
            or not np.all(np.isfinite(probabilities))
        ):
            raise RetrainingExecutionError(["retraining_shared_window_classes_invalid"])
        return all_features[selected], selected_ids, probabilities, target

    @staticmethod
    def _metrics(
        target: np.ndarray,
        probabilities: np.ndarray,
        threshold: float,
        false_positive_cost: float,
        false_negative_cost: float,
    ) -> SharedWindowModelMetrics:
        clipped = np.clip(probabilities, 1e-15, 1.0 - 1e-15)
        tp, fp, tn, fn = _confusion(target, probabilities, threshold)
        return SharedWindowModelMetrics(
            row_count=len(target),
            positive_count=int(np.sum(target)),
            negative_count=len(target) - int(np.sum(target)),
            threshold=threshold,
            roc_auc=_roc_auc(target, probabilities),
            pr_auc=_average_precision(target, probabilities),
            brier_score=float(np.mean((probabilities - target) ** 2)),
            log_loss=float(
                -np.mean(
                    target * np.log(clipped)
                    + (1.0 - target) * np.log(1.0 - clipped)
                )
            ),
            accuracy=(tp + tn) / len(target),
            true_positive=tp,
            false_positive=fp,
            true_negative=tn,
            false_negative=fn,
            business_cost=(
                fp * false_positive_cost + fn * false_negative_cost
            ),
        )

    @staticmethod
    def _shared_window_parquet(
        prediction_ids: list[str],
        incumbent: np.ndarray,
        challenger: np.ndarray,
        target: np.ndarray,
    ) -> bytes:
        table = pa.Table.from_arrays(
            [
                pa.array(prediction_ids, type=pa.string()),
                pa.array(incumbent, type=pa.float64()),
                pa.array(challenger, type=pa.float64()),
                pa.array(target.astype(bool), type=pa.bool_()),
            ],
            names=[
                "prediction_id",
                "incumbent_probability",
                "challenger_probability",
                "observed_label",
            ],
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

    @staticmethod
    def _validate_retry(
        manifest: RetrainingCandidateComparisonManifest,
        *,
        request: RetrainingExecutionRequest,
        requested_by: str,
        idempotency_key: str,
        comparison_id: str,
    ) -> None:
        authorization = manifest.authorization
        if (
            manifest.comparison_id != comparison_id
            or authorization.requested_by != requested_by
            or authorization.actor_roles != request.actor_roles
            or authorization.rationale != request.rationale
            or authorization.idempotency_key != idempotency_key
        ):
            raise RetrainingExecutionError(["retraining_execution_retry_mismatch"])
