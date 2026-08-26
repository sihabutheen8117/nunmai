from pathlib import Path

import pytest

import scripts.validate_batch_scoring_worker as worker_validator
from scripts.validate_batch_scoring_worker import (
    EXPECTED_BASE_IMAGE,
    WorkerValidationError,
    validate_worker,
)


DEFINITIONS = Path(
    "apps/worker/dagster_batch/nunmai_batch_worker/definitions.py"
)
WORKSPACE = Path("infra/compose/dagster/workspace.batch-worker.example.yaml")


def test_dagster_batch_code_location_uses_opaque_command_and_durable_coordinator() -> None:
    source = DEFINITIONS.read_text(encoding="utf-8")
    workspace = WORKSPACE.read_text(encoding="utf-8")

    compile(source, str(DEFINITIONS), "exec")
    assert '@dg.job(name="nunmai_batch_prediction")' in source
    assert '@dg.op(name="execute_batch_prediction"' in source
    assert "BatchOrchestrationCommand.model_validate" in source
    assert "coordinator.execute_attempt" in source
    assert "raw_csv" not in COMMAND_CONFIG_SOURCE(source)
    assert "host: batch-worker" in workspace
    assert "location_name: nunmai_batch_worker" in workspace


def test_batch_scoring_worker_boundary_is_reproducible() -> None:
    summary = validate_worker()

    assert summary.package_count == 130
    assert summary.hash_count == 2644
    assert summary.base_image == EXPECTED_BASE_IMAGE
    assert len(summary.lock_sha256) == 64


def test_batch_scoring_release_workflow_fails_closed_when_signature_verification_drifts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release = worker_validator.RELEASE_WORKFLOW_PATH.read_text(encoding="utf-8")
    drifted = tmp_path / "batch-scoring-worker-release.yml"
    drifted.write_text(
        release.replace("cosign verify --output json", "cosign inspect"),
        encoding="utf-8",
    )
    monkeypatch.setattr(worker_validator, "RELEASE_WORKFLOW_PATH", drifted)

    with pytest.raises(
        WorkerValidationError,
        match="batch-scoring release provenance controls changed: cosign verify",
    ):
        validate_worker()


def COMMAND_CONFIG_SOURCE(source: str) -> str:
    start = source.index("COMMAND_CONFIG")
    end = source.index("@dg.op", start)
    return source[start:end]
