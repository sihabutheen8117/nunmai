"""Experiment-tracking adapters with immutable Nunmai evidence as authority."""

from datetime import datetime
import json
from typing import Any, Protocol, runtime_checkable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from nunmai_adapters.artifacts import ArtifactStore
from nunmai_contracts.baseline import (
    BaselineExperimentManifest,
    ExperimentTrackingBackend,
)
from nunmai_contracts.candidate import CandidateExperimentManifest
from nunmai_contracts.source_snapshot import contract_fingerprint


ExperimentManifest = BaselineExperimentManifest | CandidateExperimentManifest
ExperimentManifestClass = type[BaselineExperimentManifest] | type[CandidateExperimentManifest]


def _manifest_bytes(manifest: ExperimentManifest) -> bytes:
    return (
        json.dumps(
            manifest.model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")


class ExperimentTrackingError(RuntimeError):
    """Safe, machine-readable failure at the external tracking boundary."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class _MlflowRestError(ExperimentTrackingError):
    def __init__(self, status: int, error_code: str | None = None) -> None:
        self.status = status
        self.error_code = error_code
        super().__init__("mlflow_request_failed")


@runtime_checkable
class ExperimentTracker(Protocol):
    backend_name: ExperimentTrackingBackend

    def get_experiment(
        self,
        manifest_uri: str,
        manifest_type: ExperimentManifestClass = BaselineExperimentManifest,
    ) -> ExperimentManifest | None: ...

    def publish_experiment(
        self,
        manifest: ExperimentManifest,
    ) -> ExperimentManifest: ...


class LocalEvidenceExperimentTracker(ExperimentTracker):
    """Publish an immutable experiment manifest last through ArtifactStore."""

    backend_name = ExperimentTrackingBackend.LOCAL_EVIDENCE

    def __init__(self, artifact_store: ArtifactStore) -> None:
        self.artifact_store = artifact_store

    def get_experiment(
        self,
        manifest_uri: str,
        manifest_type: ExperimentManifestClass = BaselineExperimentManifest,
    ) -> ExperimentManifest | None:
        if not self.artifact_store.exists(manifest_uri):
            return None
        return manifest_type.model_validate_json(
            self.artifact_store.read_bytes(manifest_uri)
        )

    def publish_experiment(
        self,
        manifest: ExperimentManifest,
    ) -> ExperimentManifest:
        self.artifact_store.put_immutable(
            manifest.manifest_uri,
            _manifest_bytes(manifest),
        )
        return manifest


class MlflowTransport(Protocol):
    def request_json(
        self,
        method: str,
        path: str,
        *,
        payload: dict[str, object] | None = None,
        query: dict[str, str] | None = None,
    ) -> dict[str, Any]: ...


class UrllibMlflowTransport(MlflowTransport):
    """Small MLflow REST transport without the heavyweight MLflow SDK."""

    def __init__(
        self,
        tracking_uri: str,
        *,
        timeout_seconds: float = 10.0,
        bearer_token: str | None = None,
    ) -> None:
        parsed = urlsplit(tracking_uri)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(
                "MLflow tracking URI must be an HTTP(S) origin without credentials"
            )
        if not 0.1 <= timeout_seconds <= 120.0:
            raise ValueError("MLflow timeout must be between 0.1 and 120 seconds")
        self.base_uri = tracking_uri.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.bearer_token = bearer_token

    def request_json(
        self,
        method: str,
        path: str,
        *,
        payload: dict[str, object] | None = None,
        query: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        url = self.base_uri + path
        if query:
            url += "?" + urlencode(query)
        data = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(
                payload,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if self.bearer_token:
            headers["Authorization"] = f"Bearer {self.bearer_token}"
        request = Request(url, data=data, headers=headers, method=method)
        try:
            with urlopen(request, timeout=self.timeout_seconds) as response:
                content = response.read()
        except HTTPError as exc:
            error_code: str | None = None
            try:
                body = json.loads(exc.read(65_536))
                if isinstance(body, dict) and isinstance(body.get("error_code"), str):
                    error_code = body["error_code"]
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                pass
            raise _MlflowRestError(exc.code, error_code) from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise ExperimentTrackingError("mlflow_unavailable") from exc
        if not content:
            return {}
        try:
            value = json.loads(content)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ExperimentTrackingError("mlflow_response_is_not_json") from exc
        if not isinstance(value, dict):
            raise ExperimentTrackingError("mlflow_response_shape_invalid")
        return value


def _pairs(items: object) -> dict[str, str]:
    if not isinstance(items, list):
        return {}
    result: dict[str, str] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        key = item.get("key")
        value = item.get("value")
        if isinstance(key, str) and isinstance(value, str):
            result[key] = value
    return result


def _timestamp_milliseconds(value: datetime) -> int:
    return int(value.timestamp() * 1000)


def _parse_datetime(value: str, blocker: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ExperimentTrackingError(blocker) from exc
    if parsed.tzinfo is None:
        raise ExperimentTrackingError(blocker)
    return parsed


def _string_value(value: object) -> str:
    if isinstance(value, bool):
        return str(value).lower()
    return str(value)


class MlflowRestExperimentTracker(ExperimentTracker):
    """Mirror aggregate experiment evidence to MLflow and publish Nunmai last."""

    backend_name = ExperimentTrackingBackend.MLFLOW_REST
    api_prefix = "/api/2.0/mlflow"

    def __init__(
        self,
        artifact_store: ArtifactStore,
        tracking_uri: str,
        *,
        transport: MlflowTransport | None = None,
        timeout_seconds: float = 10.0,
        bearer_token: str | None = None,
    ) -> None:
        self.artifact_store = artifact_store
        self.local = LocalEvidenceExperimentTracker(artifact_store)
        self.transport = transport or UrllibMlflowTransport(
            tracking_uri,
            timeout_seconds=timeout_seconds,
            bearer_token=bearer_token,
        )

    @staticmethod
    def _experiment_name(manifest: ExperimentManifest) -> str:
        return f"nunmai/{manifest.organization_id}/{manifest.project_id}"

    @staticmethod
    def _core_tags(manifest: ExperimentManifest) -> dict[str, str]:
        return {
            "nunmai.managed_by": "nunmai",
            "nunmai.organization_id": manifest.organization_id,
            "nunmai.project_id": manifest.project_id,
            "nunmai.experiment_id": manifest.experiment_id,
            "nunmai.preparation_run_id": manifest.preparation_run_id,
            "nunmai.prepared_manifest_sha256": manifest.prepared_manifest_sha256,
            "nunmai.code_image_digest": manifest.code_image_digest,
        }

    @staticmethod
    def _require_tags(actual: dict[str, str], expected: dict[str, str]) -> None:
        if any(actual.get(key) != value for key, value in expected.items()):
            raise ExperimentTrackingError("mlflow_lineage_mismatch")

    def _get_or_create_experiment(
        self,
        manifest: ExperimentManifest,
    ) -> str:
        name = self._experiment_name(manifest)
        created_experiment_id: str | None = None
        expected_tags = {
            "nunmai.managed_by": "nunmai",
            "nunmai.organization_id": manifest.organization_id,
            "nunmai.project_id": manifest.project_id,
        }
        try:
            response = self.transport.request_json(
                "GET",
                f"{self.api_prefix}/experiments/get-by-name",
                query={"experiment_name": name},
            )
        except _MlflowRestError as exc:
            if exc.status != 404 and exc.error_code != "RESOURCE_DOES_NOT_EXIST":
                raise
            try:
                created = self.transport.request_json(
                    "POST",
                    f"{self.api_prefix}/experiments/create",
                    payload={
                        "name": name,
                        "tags": [
                            {"key": key, "value": value}
                            for key, value in expected_tags.items()
                        ],
                    },
                )
                experiment_id = created.get("experiment_id")
                if not isinstance(experiment_id, str) or not experiment_id:
                    raise ExperimentTrackingError("mlflow_experiment_id_missing")
                created_experiment_id = experiment_id
                response = self.transport.request_json(
                    "GET",
                    f"{self.api_prefix}/experiments/get-by-name",
                    query={"experiment_name": name},
                )
            except _MlflowRestError as create_exc:
                if create_exc.error_code != "RESOURCE_ALREADY_EXISTS":
                    raise
                response = self.transport.request_json(
                    "GET",
                    f"{self.api_prefix}/experiments/get-by-name",
                    query={"experiment_name": name},
                )
        experiment = response.get("experiment")
        if not isinstance(experiment, dict):
            raise ExperimentTrackingError("mlflow_experiment_shape_invalid")
        experiment_id = experiment.get("experiment_id")
        if not isinstance(experiment_id, str) or not experiment_id:
            raise ExperimentTrackingError("mlflow_experiment_id_missing")
        if created_experiment_id is not None and experiment_id != created_experiment_id:
            raise ExperimentTrackingError("mlflow_experiment_id_mismatch")
        self._require_tags(_pairs(experiment.get("tags")), expected_tags)
        if experiment.get("lifecycle_stage") not in {None, "active"}:
            raise ExperimentTrackingError("mlflow_experiment_not_active")
        return experiment_id

    def _search_run(
        self,
        remote_experiment_id: str,
        manifest: ExperimentManifest,
    ) -> dict[str, Any] | None:
        response = self.transport.request_json(
            "POST",
            f"{self.api_prefix}/runs/search",
            payload={
                "experiment_ids": [remote_experiment_id],
                "filter": (
                    'tags."nunmai.experiment_id" = '
                    f"'{manifest.experiment_id}'"
                ),
                "max_results": 10,
            },
        )
        runs = response.get("runs", [])
        if not isinstance(runs, list):
            raise ExperimentTrackingError("mlflow_run_search_shape_invalid")
        if len(runs) > 1:
            raise ExperimentTrackingError("mlflow_duplicate_runs")
        if not runs:
            return None
        run = runs[0]
        if not isinstance(run, dict):
            raise ExperimentTrackingError("mlflow_run_shape_invalid")
        return run

    def _create_run(
        self,
        remote_experiment_id: str,
        manifest: ExperimentManifest,
    ) -> dict[str, Any]:
        response = self.transport.request_json(
            "POST",
            f"{self.api_prefix}/runs/create",
            payload={
                "experiment_id": remote_experiment_id,
                "run_name": manifest.training_run_id,
                "start_time": _timestamp_milliseconds(manifest.created_at),
                "tags": [
                    {"key": key, "value": value}
                    for key, value in {
                        **self._core_tags(manifest),
                        "mlflow.user": manifest.created_by,
                    }.items()
                ],
            },
        )
        run = response.get("run")
        if not isinstance(run, dict):
            raise ExperimentTrackingError("mlflow_run_shape_invalid")
        return run

    def _final_manifest(
        self,
        manifest: ExperimentManifest,
        remote_experiment_id: str,
        remote_run_id: str,
        tags: dict[str, str],
    ) -> ExperimentManifest:
        update: dict[str, object] = {
            "tracking_backend": ExperimentTrackingBackend.MLFLOW_REST,
            "tracking_experiment_id": remote_experiment_id,
            "tracking_run_id": remote_run_id,
        }
        created_at = tags.get("nunmai.created_at")
        authorized_at = tags.get("nunmai.authorized_at")
        if (created_at is None) != (authorized_at is None):
            raise ExperimentTrackingError("mlflow_manifest_timestamps_incomplete")
        if created_at is not None and authorized_at is not None:
            update["created_at"] = _parse_datetime(
                created_at,
                "mlflow_created_at_invalid",
            )
            update["authorized_at"] = _parse_datetime(
                authorized_at,
                "mlflow_authorized_at_invalid",
            )
        final = type(manifest).model_validate(
            manifest.model_copy(update=update).model_dump(mode="python")
        )
        expected_sha256 = tags.get("nunmai.manifest_sha256")
        if expected_sha256 is not None and expected_sha256 != contract_fingerprint(final):
            raise ExperimentTrackingError("mlflow_manifest_fingerprint_mismatch")
        return final

    @staticmethod
    def _params(manifest: ExperimentManifest) -> list[dict[str, str]]:
        values: dict[str, object] = {
            "experiment_id": manifest.experiment_id,
            "training_run_id": manifest.training_run_id,
            "model_version_id": manifest.model_version_id,
            "plan_id": manifest.plan_id,
            "preparation_run_id": manifest.preparation_run_id,
            "prepared_manifest_sha256": manifest.prepared_manifest_sha256,
            "plan_sha256": manifest.plan_sha256,
            "code_image_digest": manifest.code_image_digest,
            "model_artifact_sha256": manifest.model_artifact.sha256,
            "signature_artifact_sha256": manifest.signature_artifact.sha256,
            "metrics_artifact_sha256": manifest.metrics_artifact.sha256,
            "manifest_uri": manifest.manifest_uri,
        }
        if isinstance(manifest, BaselineExperimentManifest):
            values.update(
                {
                    "algorithm": manifest.algorithm,
                    "trainer_version": manifest.trainer_version,
                    **{
                        f"hyperparameter.{key}": value
                        for key, value in manifest.hyperparameters.model_dump(
                            mode="json"
                        ).items()
                    },
                }
            )
        else:
            values.update(
                {
                    "engine": manifest.engine,
                    "engine_version": manifest.engine_version,
                    "random_seed": manifest.random_seed,
                    "reproducibility": manifest.reproducibility,
                    "baseline_experiment_id": manifest.baseline_experiment_id,
                    "baseline_model_version_id": manifest.baseline_model_version_id,
                    "baseline_manifest_sha256": manifest.baseline_manifest_sha256,
                    "selected_model_name": manifest.selected_model_name,
                    "selected_model_type": manifest.selected_model_type,
                    "recommendation": manifest.recommendation,
                    "resource.time_limit_seconds": (
                        manifest.resource_budget.time_limit_seconds
                    ),
                    "resource.cpu_count": manifest.resource_budget.cpu_count,
                    "resource.memory_limit_gb": (
                        manifest.resource_budget.memory_limit_gb
                    ),
                    "resource.gpu_count": manifest.resource_budget.gpu_count,
                    "resource.max_estimated_cost_usd": (
                        manifest.resource_budget.max_estimated_cost_usd
                    ),
                    "resource.cpu_hour_cost_usd": (
                        manifest.resource_budget.cpu_hour_cost_usd
                    ),
                    "resource.gpu_hour_cost_usd": (
                        manifest.resource_budget.gpu_hour_cost_usd
                    ),
                    "leaderboard_artifact_sha256": (
                        manifest.leaderboard_artifact.sha256
                    ),
                    "explanation_artifact_sha256": (
                        manifest.explanation_artifact.sha256
                    ),
                    "model_card_artifact_sha256": manifest.model_card_artifact.sha256,
                }
            )
        values.update(
            {
                f"partition.{kind.value}.sha256": value
                for kind, value in manifest.partition_sha256s.items()
            }
        )
        params = [
            {"key": key, "value": _string_value(value)}
            for key, value in values.items()
        ]
        if any(len(item["key"]) > 250 or len(item["value"]) > 250 for item in params):
            raise ExperimentTrackingError("mlflow_parameter_limit_exceeded")
        return params

    @staticmethod
    def _metrics(manifest: ExperimentManifest) -> list[dict[str, object]]:
        timestamp = _timestamp_milliseconds(manifest.created_at)
        values: dict[str, float] = {
            "validation.selected_threshold": manifest.selected_threshold,
        }
        if isinstance(manifest, BaselineExperimentManifest):
            values.update(
                {
                    "training.completed_epochs": float(manifest.completed_epochs),
                    "training.final_loss": manifest.final_training_loss,
                    "training.converged": 1.0 if manifest.converged else 0.0,
                }
            )
        else:
            values.update(
                {
                    "training.duration_seconds": (
                        manifest.resource_usage.training_duration_seconds
                    ),
                    "validation.inference_latency_ms_per_row": (
                        manifest.resource_usage.validation_inference_latency_ms_per_row
                    ),
                    "training.model_count": float(
                        manifest.resource_usage.trained_model_count
                    ),
                    "training.budget_adhered": (
                        1.0 if manifest.resource_usage.budget_adhered else 0.0
                    ),
                    "training.estimated_cost_usd": (
                        manifest.resource_usage.estimated_cost_usd
                    ),
                    "training.cost_budget_adhered": (
                        1.0 if manifest.resource_usage.cost_budget_adhered else 0.0
                    ),
                }
            )
            for comparison in manifest.baseline_comparisons:
                values[
                    f"{comparison.partition.value}.baseline_improvement"
                ] = comparison.absolute_improvement
        for metric in manifest.metrics:
            prefix = metric.partition.value
            values.update(
                {
                    f"{prefix}.row_count": float(metric.row_count),
                    f"{prefix}.positive_count": float(metric.positive_count),
                    f"{prefix}.negative_count": float(metric.negative_count),
                    f"{prefix}.roc_auc": metric.roc_auc,
                    f"{prefix}.pr_auc": metric.pr_auc,
                    f"{prefix}.brier_score": metric.brier_score,
                    f"{prefix}.log_loss": metric.log_loss,
                    f"{prefix}.accuracy": metric.accuracy,
                    f"{prefix}.true_positive": float(metric.true_positive),
                    f"{prefix}.false_positive": float(metric.false_positive),
                    f"{prefix}.true_negative": float(metric.true_negative),
                    f"{prefix}.false_negative": float(metric.false_negative),
                    f"{prefix}.business_cost": metric.business_cost,
                }
            )
        return [
            {"key": key, "value": value, "timestamp": timestamp, "step": 0}
            for key, value in values.items()
        ]

    def _log_and_finish(
        self,
        manifest: ExperimentManifest,
        remote_run_id: str,
    ) -> None:
        tags = {
            **self._core_tags(manifest),
            "nunmai.training_run_id": manifest.training_run_id,
            "nunmai.model_version_id": manifest.model_version_id,
            "nunmai.plan_id": manifest.plan_id,
            "nunmai.manifest_uri": manifest.manifest_uri,
            "nunmai.authorized_at": manifest.authorized_at.isoformat(),
            "nunmai.created_at": manifest.created_at.isoformat(),
            "nunmai.manifest_sha256": contract_fingerprint(manifest),
            "nunmai.model_state": manifest.model_state,
            "nunmai.tracking_backend": manifest.tracking_backend,
        }
        tag_items = [
            {"key": key, "value": _string_value(value)}
            for key, value in tags.items()
        ]
        if any(
            len(item["key"]) > 250 or len(item["value"]) > 250
            for item in tag_items
        ):
            raise ExperimentTrackingError("mlflow_tag_limit_exceeded")
        self.transport.request_json(
            "POST",
            f"{self.api_prefix}/runs/log-batch",
            payload={
                "run_id": remote_run_id,
                "metrics": self._metrics(manifest),
                "params": self._params(manifest),
                "tags": tag_items,
            },
        )
        self.transport.request_json(
            "POST",
            f"{self.api_prefix}/runs/update",
            payload={
                "run_id": remote_run_id,
                "status": "FINISHED",
                "end_time": _timestamp_milliseconds(manifest.created_at),
            },
        )

    def _validate_remote_run(
        self,
        manifest: ExperimentManifest,
        run: dict[str, Any],
    ) -> tuple[str, str, dict[str, str], str]:
        info = run.get("info")
        data = run.get("data", {})
        if not isinstance(info, dict) or not isinstance(data, dict):
            raise ExperimentTrackingError("mlflow_run_shape_invalid")
        remote_run_id = info.get("run_id")
        remote_experiment_id = info.get("experiment_id")
        status = info.get("status", "RUNNING")
        if (
            not isinstance(remote_run_id, str)
            or not remote_run_id
            or not isinstance(remote_experiment_id, str)
            or not remote_experiment_id
            or not isinstance(status, str)
        ):
            raise ExperimentTrackingError("mlflow_run_info_invalid")
        tags = _pairs(data.get("tags"))
        self._require_tags(tags, self._core_tags(manifest))
        return remote_run_id, remote_experiment_id, tags, status

    def _get_run(self, remote_run_id: str) -> dict[str, Any]:
        response = self.transport.request_json(
            "GET",
            f"{self.api_prefix}/runs/get",
            query={"run_id": remote_run_id},
        )
        run = response.get("run")
        if not isinstance(run, dict):
            raise ExperimentTrackingError("mlflow_run_shape_invalid")
        return run

    def get_experiment(
        self,
        manifest_uri: str,
        manifest_type: ExperimentManifestClass = BaselineExperimentManifest,
    ) -> ExperimentManifest | None:
        manifest = self.local.get_experiment(manifest_uri, manifest_type)
        if manifest is None:
            return None
        if manifest.tracking_backend != ExperimentTrackingBackend.MLFLOW_REST:
            raise ExperimentTrackingError("tracking_backend_mismatch")
        assert manifest.tracking_run_id is not None
        assert manifest.tracking_experiment_id is not None
        run = self._get_run(manifest.tracking_run_id)
        remote_run_id, remote_experiment_id, tags, status = self._validate_remote_run(
            manifest,
            run,
        )
        if (
            remote_run_id != manifest.tracking_run_id
            or remote_experiment_id != manifest.tracking_experiment_id
            or status != "FINISHED"
            or tags.get("nunmai.manifest_sha256") != contract_fingerprint(manifest)
        ):
            raise ExperimentTrackingError("mlflow_retained_run_mismatch")
        return manifest

    def publish_experiment(
        self,
        manifest: ExperimentManifest,
    ) -> ExperimentManifest:
        if manifest.tracking_backend != ExperimentTrackingBackend.LOCAL_EVIDENCE:
            raise ExperimentTrackingError("tracking_manifest_is_not_unpublished")
        remote_experiment_id = self._get_or_create_experiment(manifest)
        run = self._search_run(remote_experiment_id, manifest)
        if run is None:
            run = self._create_run(remote_experiment_id, manifest)
        remote_run_id, actual_experiment_id, tags, status = self._validate_remote_run(
            manifest,
            run,
        )
        if actual_experiment_id != remote_experiment_id:
            raise ExperimentTrackingError("mlflow_experiment_lineage_mismatch")
        final = self._final_manifest(
            manifest,
            remote_experiment_id,
            remote_run_id,
            tags,
        )
        if status == "RUNNING":
            self._log_and_finish(final, remote_run_id)
            run = self._get_run(remote_run_id)
            _, _, tags, status = self._validate_remote_run(final, run)
        if status != "FINISHED":
            raise ExperimentTrackingError("mlflow_run_not_finished")
        if tags.get("nunmai.manifest_sha256") != contract_fingerprint(final):
            raise ExperimentTrackingError("mlflow_manifest_fingerprint_mismatch")
        self.local.publish_experiment(final)
        return final
