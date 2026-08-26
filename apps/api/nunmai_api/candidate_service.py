"""Governed, budget-constrained candidate training over frozen evidence."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
import hashlib
import json

import numpy as np

from nunmai_adapters.artifacts import ArtifactStore, ArtifactStoreError
from nunmai_adapters.autogluon_candidate import (
    CandidateRuntimeError,
    CandidateTrainer,
)
from nunmai_adapters.tracking import ExperimentTracker, LocalEvidenceExperimentTracker
from nunmai_api.baseline_service import (
    SERVICE_ACTOR_ID,
    _metrics,
    _read_partition,
    _select_threshold,
    validate_baseline_artifacts,
)
from nunmai_api.preparation_service import validate_prepared_artifacts
from nunmai_contracts.baseline import (
    BaselineExperimentManifest,
    experiment_artifact_prefix,
    model_artifact_prefix,
)
from nunmai_contracts.candidate import (
    BaselineComparison,
    CandidateArtifact,
    CandidateExperimentManifest,
    CandidateFeatureImportance,
    CandidateLeaderboardEntry,
    CandidateRecommendation,
    CandidateResourceBudget,
    CandidateResourceUsage,
)
from nunmai_contracts.governance import (
    ActorRole,
    ApprovalKind,
    ApprovalPolicySnapshot,
    ApprovalRequest,
    ApprovalRequirement,
    ModelStateAction,
    ModelVersionState,
    ResourceReference,
    ResourceType,
    transition_model_state,
)
from nunmai_contracts.identifiers import idempotent_id
from nunmai_contracts.pipeline_plan import TaskType
from nunmai_contracts.prediction_design import (
    PredictionDesignReview,
    authorize_prediction_design_execution,
)
from nunmai_contracts.prepared_dataset import (
    PreparedDatasetManifest,
    PreparedPartitionKind,
)
from nunmai_contracts.source_snapshot import contract_fingerprint


def _utc_now() -> datetime:
    return datetime.now(UTC)


class CandidateTrainingError(ValueError):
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


def _artifact(
    store: ArtifactStore,
    uri: str,
    content: bytes,
    media_type: str,
) -> CandidateArtifact:
    stored = store.put_immutable(uri, content)
    return CandidateArtifact(
        uri=stored.uri,
        media_type=media_type,
        byte_size=stored.byte_size,
        sha256=stored.sha256,
    )


def _metric(
    manifest: BaselineExperimentManifest | CandidateExperimentManifest,
    partition: PreparedPartitionKind,
):
    return next(item for item in manifest.metrics if item.partition == partition)


def validate_candidate_artifacts(
    artifact_store: ArtifactStore,
    manifest: CandidateExperimentManifest,
) -> None:
    for artifact in (
        manifest.model_artifact,
        manifest.signature_artifact,
        manifest.metrics_artifact,
        manifest.leaderboard_artifact,
        manifest.explanation_artifact,
        manifest.model_card_artifact,
    ):
        try:
            content = artifact_store.read_bytes(artifact.uri)
        except ArtifactStoreError as exc:
            raise CandidateTrainingError(["candidate_artifact_missing"]) from exc
        if (
            len(content) != artifact.byte_size
            or hashlib.sha256(content).hexdigest() != artifact.sha256
        ):
            raise CandidateTrainingError(["candidate_artifact_fingerprint_mismatch"])


class AutoGluonCandidateService:
    version = "nunmai-autogluon-candidate-v1"

    def __init__(
        self,
        artifact_store: ArtifactStore,
        trainer: CandidateTrainer,
        *,
        tracker: ExperimentTracker | None = None,
        clock: Callable[[], datetime] = _utc_now,
        created_by: str = SERVICE_ACTOR_ID,
        code_image_digest: str | None = None,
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
        self.tracker = tracker or LocalEvidenceExperimentTracker(artifact_store)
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
        runtime = f"{self.version}|engine:{trainer.engine_name}"
        self.code_image_digest = code_image_digest or (
            "sha256:" + hashlib.sha256(runtime.encode("utf-8")).hexdigest()
        )

    def execute(
        self,
        *,
        review: PredictionDesignReview,
        prepared: PreparedDatasetManifest,
        baseline: BaselineExperimentManifest,
        authorized_at: datetime,
        correlation_id: str,
        retained: CandidateExperimentManifest | None = None,
    ) -> CandidateExperimentManifest:
        plan = authorize_prediction_design_execution(review, authorized_at)
        if (
            plan.objective.task_type != TaskType.BINARY_CLASSIFICATION
            or "autogluon_tabular" not in plan.training.candidate_families
            or plan.training.primary_metric != "roc_auc"
        ):
            raise CandidateTrainingError(["unsupported_candidate_training_plan"])

        prepared_sha256 = contract_fingerprint(prepared)
        baseline_sha256 = contract_fingerprint(baseline)
        if (
            prepared.organization_id != plan.organization_id
            or prepared.project_id != plan.project_id
            or prepared.plan_id != plan.plan_id
            or prepared.plan_sha256 != review.proposal.plan_sha256
            or baseline.organization_id != plan.organization_id
            or baseline.project_id != plan.project_id
            or baseline.plan_id != plan.plan_id
            or baseline.preparation_run_id != prepared.preparation_run_id
            or baseline.prepared_manifest_sha256 != prepared_sha256
            or baseline.plan_sha256 != review.proposal.plan_sha256
        ):
            raise CandidateTrainingError(["candidate_lineage_mismatch"])
        try:
            validate_prepared_artifacts(self.artifact_store, prepared)
            validate_baseline_artifacts(self.artifact_store, baseline)
        except ValueError as exc:
            raise CandidateTrainingError(["candidate_input_artifact_invalid"]) from exc

        experiment_id = idempotent_id(
            "exp",
            baseline.experiment_id,
            self.version,
        )
        training_run_id = idempotent_id("run", experiment_id, "train-select-finalize")
        model_version_id = idempotent_id("mdl", experiment_id, "candidate")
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
                or retained.baseline_experiment_id != baseline.experiment_id
                or retained.baseline_manifest_sha256 != baseline_sha256
                or retained.prepared_manifest_sha256 != prepared_sha256
                or retained.manifest_uri != manifest_uri
            ):
                raise CandidateTrainingError(["retained_candidate_evidence_mismatch"])
            tracked = self.tracker.get_experiment(
                manifest_uri,
                CandidateExperimentManifest,
            )
            if tracked is None:
                raise CandidateTrainingError(["retained_candidate_manifest_missing"])
            if tracked != retained:
                raise CandidateTrainingError(["retained_candidate_tracking_mismatch"])
            validate_candidate_artifacts(self.artifact_store, retained)
            return retained
        existing = self.tracker.get_experiment(
            manifest_uri,
            CandidateExperimentManifest,
        )
        if existing is not None:
            if not isinstance(existing, CandidateExperimentManifest) or (
                existing.baseline_experiment_id != baseline.experiment_id
                or existing.baseline_manifest_sha256 != baseline_sha256
                or existing.prepared_manifest_sha256 != prepared_sha256
            ):
                raise CandidateTrainingError(["existing_candidate_evidence_mismatch"])
            validate_candidate_artifacts(self.artifact_store, existing)
            return existing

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
        partitions = {item.kind: item for item in prepared.partitions}
        matrices: dict[PreparedPartitionKind, tuple[np.ndarray, np.ndarray]] = {}
        for kind in PreparedPartitionKind:
            matrices[kind] = _read_partition(
                self.artifact_store,
                partitions[kind],
                prepared,
                plan.objective.positive_class,
            )

        session = None
        try:
            session = self.trainer.fit_select(
                feature_names=prepared.feature_columns,
                train_features=matrices[PreparedPartitionKind.TRAIN][0],
                train_target=matrices[PreparedPartitionKind.TRAIN][1],
                validation_features=matrices[PreparedPartitionKind.VALIDATION][0],
                validation_target=matrices[PreparedPartitionKind.VALIDATION][1],
                random_seed=plan.split.random_seed,
                budget=budget,
                allowed_model_types=self.allowed_model_types,
            )
            probabilities = {
                kind: np.asarray(session.predict_positive(features), dtype=np.float64)
                for kind, (features, _) in matrices.items()
            }
            for kind, values in probabilities.items():
                if (
                    values.shape != (partitions[kind].row_count,)
                    or not np.all(np.isfinite(values))
                    or np.any(values < 0)
                    or np.any(values > 1)
                ):
                    raise CandidateTrainingError(["candidate_probability_evidence_invalid"])
            model_bundle = session.export_model_bundle()
            engine_version = session.engine_version
            selected_model_name = session.selected_model_name
            selected_model_type = session.selected_model_type
            duration_seconds = session.training_duration_seconds
            latency_ms = session.validation_inference_latency_ms_per_row
            runtime_leaderboard = session.leaderboard
            runtime_importance = session.feature_importance
        except CandidateRuntimeError as exc:
            raise CandidateTrainingError([exc.code]) from exc
        finally:
            if session is not None:
                session.close()

        if (
            not model_bundle
            or not runtime_leaderboard
            or len(runtime_leaderboard) > budget.candidate_limit
            or not runtime_importance
            or selected_model_name not in {item.model_name for item in runtime_leaderboard}
        ):
            raise CandidateTrainingError(["candidate_runtime_evidence_incomplete"])
        leaderboard = [
            CandidateLeaderboardEntry(
                rank=index,
                model_name=item.model_name,
                model_type=item.model_type,
                validation_score=item.validation_score,
                fit_time_seconds=item.fit_time_seconds,
                validation_prediction_time_seconds=(
                    item.validation_prediction_time_seconds
                ),
                selected=item.model_name == selected_model_name,
            )
            for index, item in enumerate(
                sorted(
                    runtime_leaderboard,
                    key=lambda item: (-item.validation_score, item.model_name),
                ),
                start=1,
            )
        ]
        feature_importance = [
            CandidateFeatureImportance(feature=name, importance=value)
            for name, value in sorted(
                runtime_importance,
                key=lambda item: (-abs(item[1]), item[0]),
            )
        ]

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
        validation_improvement = (
            _metric_from(metrics, PreparedPartitionKind.VALIDATION).roc_auc
            - _metric(baseline, PreparedPartitionKind.VALIDATION).roc_auc
        )
        test_improvement = (
            _metric_from(metrics, PreparedPartitionKind.TEST).roc_auc
            - _metric(baseline, PreparedPartitionKind.TEST).roc_auc
        )
        validation_passed = validation_improvement >= plan.training.materiality_threshold
        test_comparison_passed = test_improvement >= 0
        test_passed = (
            not plan.evaluation.require_baseline_improvement or test_comparison_passed
        )
        estimated_cost_usd = duration_seconds / 3600.0 * (
            budget.cpu_count * budget.cpu_hour_cost_usd
            + budget.gpu_count * budget.gpu_hour_cost_usd
        )
        cost_budget_adhered = estimated_cost_usd <= budget.max_estimated_cost_usd
        budget_adhered = (
            duration_seconds <= budget.time_limit_seconds and cost_budget_adhered
        )
        latency_passed = latency_ms <= plan.evaluation.max_inference_latency_ms
        reasons: list[str] = []
        if not validation_passed:
            reasons.append("validation_materiality_not_met")
        if not test_passed:
            reasons.append("test_baseline_improvement_not_confirmed")
        if not budget_adhered:
            if duration_seconds > budget.time_limit_seconds:
                reasons.append("training_time_budget_exceeded")
            if not cost_budget_adhered:
                reasons.append("estimated_cost_budget_exceeded")
        if not latency_passed:
            reasons.append("inference_latency_limit_exceeded")
        if not reasons:
            reasons.append("all_candidate_gates_passed")
        recommendation = (
            CandidateRecommendation.NOMINATE
            if reasons == ["all_candidate_gates_passed"]
            else CandidateRecommendation.NO_GO
        )
        model_state = (
            transition_model_state(
                ModelVersionState.REGISTERED,
                ModelStateAction.NOMINATE,
            )
            if recommendation == CandidateRecommendation.NOMINATE
            else ModelVersionState.REGISTERED
        )
        comparisons = [
            BaselineComparison(
                partition=PreparedPartitionKind.VALIDATION,
                baseline_value=_metric(
                    baseline,
                    PreparedPartitionKind.VALIDATION,
                ).roc_auc,
                candidate_value=_metric_from(
                    metrics,
                    PreparedPartitionKind.VALIDATION,
                ).roc_auc,
                absolute_improvement=validation_improvement,
                required_improvement=plan.training.materiality_threshold,
                passed=validation_passed,
            ),
            BaselineComparison(
                partition=PreparedPartitionKind.TEST,
                baseline_value=_metric(baseline, PreparedPartitionKind.TEST).roc_auc,
                candidate_value=_metric_from(
                    metrics,
                    PreparedPartitionKind.TEST,
                ).roc_auc,
                absolute_improvement=test_improvement,
                required_improvement=0,
                passed=test_comparison_passed,
            ),
        ]

        model_artifact = _artifact(
            self.artifact_store,
            f"{model_prefix}model.zip",
            model_bundle,
            "application/zip",
        )
        signature_artifact = _artifact(
            self.artifact_store,
            f"{model_prefix}signature.json",
            _json_bytes(
                {
                    "schema_version": "1.0.0",
                    "model_version_id": model_version_id,
                    "engine": "autogluon_tabular",
                    "engine_version": engine_version,
                    "selected_model_name": selected_model_name,
                    "inputs": [
                        {"name": name, "type": "float64", "required": True}
                        for name in prepared.feature_columns
                    ],
                    "outputs": [
                        {"name": "positive_probability", "type": "float64"},
                        {"name": "predicted_positive", "type": "boolean"},
                    ],
                    "selected_threshold": selected_threshold,
                }
            ),
            "application/json",
        )
        resource_usage = CandidateResourceUsage(
            training_duration_seconds=duration_seconds,
            validation_inference_latency_ms_per_row=latency_ms,
            trained_model_count=len(leaderboard),
            estimated_cost_usd=estimated_cost_usd,
            cost_budget_adhered=cost_budget_adhered,
            budget_adhered=budget_adhered,
        )
        metrics_artifact = _artifact(
            self.artifact_store,
            f"{experiment_prefix}metrics.json",
            _json_bytes(
                {
                    "schema_version": "1.0.0",
                    "experiment_id": experiment_id,
                    "selection_partition": "validation",
                    "test_evaluated_once": True,
                    "selected_threshold": selected_threshold,
                    "metrics": [item.model_dump(mode="json") for item in metrics],
                    "baseline_comparisons": [
                        item.model_dump(mode="json") for item in comparisons
                    ],
                    "resource_budget": budget.model_dump(mode="json"),
                    "resource_usage": resource_usage.model_dump(mode="json"),
                }
            ),
            "application/json",
        )
        leaderboard_artifact = _artifact(
            self.artifact_store,
            f"{experiment_prefix}leaderboard.json",
            _json_bytes([item.model_dump(mode="json") for item in leaderboard]),
            "application/json",
        )
        explanation_artifact = _artifact(
            self.artifact_store,
            f"{experiment_prefix}explanations.json",
            _json_bytes([item.model_dump(mode="json") for item in feature_importance]),
            "application/json",
        )
        model_card_artifact = _artifact(
            self.artifact_store,
            f"{experiment_prefix}model-card.md",
            _model_card(
                experiment_id=experiment_id,
                model_version_id=model_version_id,
                baseline_experiment_id=baseline.experiment_id,
                selected_model_name=selected_model_name,
                recommendation=recommendation,
                reasons=reasons,
                comparisons=comparisons,
                budget=budget,
                usage=resource_usage,
            ),
            "text/markdown",
        )

        created_at = max(self.clock(), authorized_at)
        approval_request = None
        approval_request_sha256 = None
        if recommendation == CandidateRecommendation.NOMINATE:
            approval_id = idempotent_id("apr", model_version_id, "candidate-acceptance")
            approval_request = ApprovalRequest(
                approval_id=approval_id,
                organization_id=plan.organization_id,
                project_id=plan.project_id,
                kind=ApprovalKind.CANDIDATE_ACCEPTANCE,
                subject=ResourceReference(
                    resource_type=ResourceType.MODEL_VERSION,
                    resource_id=model_version_id,
                    evidence_sha256=model_artifact.sha256,
                ),
                evidence=[
                    ResourceReference(
                        resource_type=ResourceType.MODEL_VERSION,
                        resource_id=baseline.model_version_id,
                        evidence_sha256=baseline_sha256,
                    ),
                    ResourceReference(
                        resource_type=ResourceType.RUN,
                        resource_id=prepared.preparation_run_id,
                        evidence_sha256=prepared_sha256,
                    ),
                    ResourceReference(
                        resource_type=ResourceType.PIPELINE_PLAN,
                        resource_id=plan.plan_id,
                        evidence_sha256=review.proposal.plan_sha256,
                    ),
                ],
                policy=ApprovalPolicySnapshot(
                    policy_version="candidate-acceptance-v1",
                    requirements=[ApprovalRequirement(role=ActorRole.ML_REVIEWER)],
                    required_distinct_approvers=1,
                    allow_requester_decision=False,
                ),
                requested_by=self.created_by,
                requested_at=created_at,
                expires_at=created_at + timedelta(days=14),
                correlation_id=correlation_id,
                idempotency_key=f"candidate-acceptance:{model_version_id}",
            )
            approval_request_sha256 = contract_fingerprint(approval_request)

        manifest = CandidateExperimentManifest(
            experiment_id=experiment_id,
            training_run_id=training_run_id,
            model_version_id=model_version_id,
            organization_id=plan.organization_id,
            project_id=plan.project_id,
            plan_id=plan.plan_id,
            preparation_run_id=prepared.preparation_run_id,
            baseline_experiment_id=baseline.experiment_id,
            baseline_model_version_id=baseline.model_version_id,
            baseline_manifest_sha256=baseline_sha256,
            prepared_manifest_sha256=prepared_sha256,
            plan_sha256=review.proposal.plan_sha256,
            partition_sha256s={item.kind: item.sha256 for item in prepared.partitions},
            engine_version=engine_version,
            random_seed=plan.split.random_seed,
            resource_budget=budget,
            resource_usage=resource_usage,
            allowed_model_types=self.allowed_model_types,
            selected_model_name=selected_model_name,
            selected_model_type=selected_model_type,
            leaderboard=leaderboard,
            selected_threshold=selected_threshold,
            metrics=metrics,
            baseline_comparisons=comparisons,
            feature_importance=feature_importance,
            recommendation=recommendation,
            recommendation_reasons=reasons,
            model_state=model_state,
            approval_request=approval_request,
            approval_request_sha256=approval_request_sha256,
            model_artifact=model_artifact,
            signature_artifact=signature_artifact,
            metrics_artifact=metrics_artifact,
            leaderboard_artifact=leaderboard_artifact,
            explanation_artifact=explanation_artifact,
            model_card_artifact=model_card_artifact,
            manifest_uri=manifest_uri,
            code_image_digest=self.code_image_digest,
            authorized_at=authorized_at,
            created_at=created_at,
            created_by=self.created_by,
        )
        tracked = self.tracker.publish_experiment(manifest)
        if not isinstance(tracked, CandidateExperimentManifest):
            raise CandidateTrainingError(["candidate_tracking_type_mismatch"])
        return tracked


def _metric_from(metrics, partition: PreparedPartitionKind):
    return next(item for item in metrics if item.partition == partition)


def _model_card(
    *,
    experiment_id: str,
    model_version_id: str,
    baseline_experiment_id: str,
    selected_model_name: str,
    recommendation: CandidateRecommendation,
    reasons: list[str],
    comparisons: list[BaselineComparison],
    budget: CandidateResourceBudget,
    usage: CandidateResourceUsage,
) -> bytes:
    comparison_lines = "\n".join(
        f"- {item.partition}: candidate ROC AUC {item.candidate_value:.6f}; "
        f"baseline {item.baseline_value:.6f}; delta {item.absolute_improvement:+.6f}; "
        f"gate {'passed' if item.passed else 'failed'}."
        for item in comparisons
    )
    reason_lines = "\n".join(f"- {item}" for item in reasons)
    content = f"""# Nunmai Candidate Model Card

- Experiment: `{experiment_id}`
- Model version: `{model_version_id}`
- Frozen baseline experiment: `{baseline_experiment_id}`
- Selected AutoGluon model: `{selected_model_name}`
- Recommendation: `{recommendation}`

## Evaluation

Model selection and threshold selection used train/validation evidence only. The test
partition was evaluated once after selection for governed confirmation.

{comparison_lines}

## Resource evidence

- Time limit: {budget.time_limit_seconds} seconds
- CPU limit: {budget.cpu_count}
- GPU limit: {budget.gpu_count}
- AutoGluon memory soft limit: {budget.memory_limit_gb} GiB
- Estimated cost limit: ${budget.max_estimated_cost_usd:.6f}
- Cost rates: CPU ${budget.cpu_hour_cost_usd:.6f}/hour; GPU ${budget.gpu_hour_cost_usd:.6f}/hour
- Observed training duration: {usage.training_duration_seconds:.6f} seconds
- Validation inference latency: {usage.validation_inference_latency_ms_per_row:.6f} ms/row
- Estimated training cost: ${usage.estimated_cost_usd:.6f}

## Recommendation reasons

{reason_lines}
"""
    return content.encode("utf-8")
