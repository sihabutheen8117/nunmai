from pathlib import Path
from typing import Any

import pytest

from nunmai_adapters.artifacts import LocalArtifactStore
from nunmai_adapters.tracking import (
    ExperimentTrackingError,
    LocalEvidenceExperimentTracker,
    MlflowRestExperimentTracker,
    UrllibMlflowTransport,
    _MlflowRestError,
)
from nunmai_api.baseline_service import LogisticBaselineService
from nunmai_api.candidate_service import AutoGluonCandidateService
from nunmai_api.tracking_dependencies import get_experiment_tracker
from nunmai_contracts.baseline import ExperimentTrackingBackend
from nunmai_contracts.source_snapshot import contract_fingerprint
from tests.domain.test_baseline import baseline_inputs
from tests.domain.test_candidate import FakeCandidateTrainer


class FakeMlflowTransport:
    def __init__(self) -> None:
        self.requests: list[
            tuple[str, str, dict[str, object] | None, dict[str, str] | None]
        ] = []
        self.experiment: dict[str, Any] | None = None
        self.run: dict[str, Any] | None = None

    @staticmethod
    def _merge_pairs(
        existing: list[dict[str, str]],
        incoming: object,
    ) -> list[dict[str, str]]:
        values = {item["key"]: item["value"] for item in existing}
        if isinstance(incoming, list):
            for item in incoming:
                if isinstance(item, dict):
                    key = item.get("key")
                    value = item.get("value")
                    if isinstance(key, str) and isinstance(value, str):
                        values[key] = value
        return [{"key": key, "value": value} for key, value in values.items()]

    def request_json(
        self,
        method: str,
        path: str,
        *,
        payload: dict[str, object] | None = None,
        query: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        self.requests.append((method, path, payload, query))
        if path.endswith("/experiments/get-by-name"):
            if self.experiment is None:
                raise _MlflowRestError(404, "RESOURCE_DOES_NOT_EXIST")
            return {"experiment": self.experiment}
        if path.endswith("/experiments/create"):
            assert payload is not None
            self.experiment = {
                "experiment_id": "42",
                "name": payload["name"],
                "lifecycle_stage": "active",
                "tags": payload["tags"],
            }
            return {"experiment_id": "42"}
        if path.endswith("/runs/search"):
            return {"runs": [] if self.run is None else [self.run]}
        if path.endswith("/runs/create"):
            assert payload is not None
            self.run = {
                "info": {
                    "run_id": "0123456789abcdef0123456789abcdef",
                    "experiment_id": payload["experiment_id"],
                    "status": "RUNNING",
                },
                "data": {"tags": payload["tags"], "params": [], "metrics": []},
            }
            return {"run": self.run}
        if path.endswith("/runs/log-batch"):
            assert payload is not None and self.run is not None
            data = self.run["data"]
            assert isinstance(data, dict)
            existing_tags = data.get("tags")
            assert isinstance(existing_tags, list)
            data["tags"] = self._merge_pairs(existing_tags, payload.get("tags"))
            data["params"] = payload["params"]
            data["metrics"] = payload["metrics"]
            return {}
        if path.endswith("/runs/update"):
            assert payload is not None and self.run is not None
            info = self.run["info"]
            assert isinstance(info, dict)
            info["status"] = payload["status"]
            info["end_time"] = payload["end_time"]
            return {"run_info": info}
        if path.endswith("/runs/get"):
            assert self.run is not None
            return {"run": self.run}
        raise AssertionError(f"unexpected MLflow request: {method} {path}")


def test_mlflow_tracker_logs_aggregate_lineage_and_exact_retry_does_not_relog(
    tmp_path: Path,
) -> None:
    store, _, review, prepared, decided_at = baseline_inputs(tmp_path)
    transport = FakeMlflowTransport()
    tracker = MlflowRestExperimentTracker(
        store,
        "http://model-tracking:5000",
        transport=transport,
    )
    service = LogisticBaselineService(store, tracker=tracker)

    first = service.execute(
        review=review,
        prepared=prepared,
        authorized_at=decided_at,
    )
    log_requests = [
        request for request in transport.requests if request[1].endswith("/runs/log-batch")
    ]

    assert first.tracking_backend == ExperimentTrackingBackend.MLFLOW_REST
    assert first.tracking_experiment_id == "42"
    assert first.tracking_run_id == "0123456789abcdef0123456789abcdef"
    assert len(log_requests) == 1
    payload = log_requests[0][2]
    assert payload is not None
    assert len(payload["metrics"]) == 43
    metric_keys = {item["key"] for item in payload["metrics"]}
    assert {"train.roc_auc", "validation.roc_auc", "test.roc_auc"}.issubset(
        metric_keys
    )
    assert b"customer_id" not in str(payload).encode()
    assert store.read_bytes(first.manifest_uri)

    repeated = service.execute(
        review=review,
        prepared=prepared,
        authorized_at=decided_at,
    )

    assert repeated == first
    assert len(
        [
            request
            for request in transport.requests
            if request[1].endswith("/runs/log-batch")
        ]
    ) == 1


def test_mlflow_tracker_logs_candidate_budget_comparison_and_lineage(
    tmp_path: Path,
) -> None:
    store, _, review, prepared, decided_at = baseline_inputs(tmp_path)
    baseline = LogisticBaselineService(store).execute(
        review=review,
        prepared=prepared,
        authorized_at=decided_at,
    )
    transport = FakeMlflowTransport()
    tracker = MlflowRestExperimentTracker(
        store,
        "http://model-tracking:5000",
        transport=transport,
    )
    service = AutoGluonCandidateService(
        store,
        FakeCandidateTrainer(),
        tracker=tracker,
    )

    manifest = service.execute(
        review=review,
        prepared=prepared,
        baseline=baseline,
        authorized_at=decided_at,
        correlation_id="corr-candidate-mlflow",
    )

    assert manifest.tracking_backend == ExperimentTrackingBackend.MLFLOW_REST
    log_request = next(
        request
        for request in transport.requests
        if request[1].endswith("/runs/log-batch")
    )
    payload = log_request[2]
    assert payload is not None
    metric_keys = {item["key"] for item in payload["metrics"]}
    assert {
        "validation.baseline_improvement",
        "test.baseline_improvement",
        "training.duration_seconds",
        "validation.inference_latency_ms_per_row",
    }.issubset(metric_keys)
    params = {item["key"]: item["value"] for item in payload["params"]}
    assert params["engine"] == "autogluon_tabular"
    assert params["baseline_experiment_id"] == baseline.experiment_id
    assert b"customer_id" not in str(payload).encode()


def test_mlflow_tracker_fails_closed_on_remote_lineage_tampering(tmp_path: Path) -> None:
    store, _, review, prepared, decided_at = baseline_inputs(tmp_path)
    transport = FakeMlflowTransport()
    tracker = MlflowRestExperimentTracker(
        store,
        "http://model-tracking:5000",
        transport=transport,
    )
    manifest = LogisticBaselineService(store, tracker=tracker).execute(
        review=review,
        prepared=prepared,
        authorized_at=decided_at,
    )
    assert transport.run is not None
    data = transport.run["data"]
    assert isinstance(data, dict)
    tags = data["tags"]
    assert isinstance(tags, list)
    for item in tags:
        if item["key"] == "nunmai.prepared_manifest_sha256":
            item["value"] = "f" * 64

    with pytest.raises(ExperimentTrackingError, match="mlflow_lineage_mismatch"):
        tracker.get_experiment(manifest.manifest_uri)


def test_tracking_dependency_is_local_by_default_and_mlflow_when_configured(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = LocalArtifactStore(tmp_path)
    monkeypatch.delenv("NUNMAI_MLFLOW_TRACKING_URI", raising=False)
    assert isinstance(
        get_experiment_tracker(store),
        LocalEvidenceExperimentTracker,
    )

    monkeypatch.setenv("NUNMAI_MLFLOW_TRACKING_URI", "http://127.0.0.1:5000")
    configured = get_experiment_tracker(store)
    assert isinstance(configured, MlflowRestExperimentTracker)


def test_mlflow_transport_rejects_credential_bearing_or_non_http_uris() -> None:
    for uri in (
        "file:///tmp/mlruns",
        "http://user:secret@localhost:5000",
        "https://tracking.example/path?token=secret",
    ):
        with pytest.raises(ValueError, match=r"HTTP\(S\) origin"):
            UrllibMlflowTransport(uri)


def test_remote_manifest_fingerprint_is_the_final_mlflow_bound_contract(
    tmp_path: Path,
) -> None:
    store, _, review, prepared, decided_at = baseline_inputs(tmp_path)
    transport = FakeMlflowTransport()
    tracker = MlflowRestExperimentTracker(
        store,
        "http://model-tracking:5000",
        transport=transport,
    )
    manifest = LogisticBaselineService(store, tracker=tracker).execute(
        review=review,
        prepared=prepared,
        authorized_at=decided_at,
    )
    assert transport.run is not None
    data = transport.run["data"]
    assert isinstance(data, dict)
    tags = data["tags"]
    assert isinstance(tags, list)
    tag_map = {item["key"]: item["value"] for item in tags}
    assert tag_map["nunmai.manifest_sha256"] == contract_fingerprint(manifest)
