"""Static acceptance tests for the isolated AutoGluon worker runtime."""

from pathlib import Path

import pytest

import scripts.validate_autogluon_worker as worker_validator
from scripts.validate_autogluon_worker import (
    EXPECTED_BASE_IMAGE,
    WorkerValidationError,
    validate_worker,
)


def test_autogluon_worker_boundary_is_reproducible() -> None:
    summary = validate_worker()

    assert summary.package_count == 47
    assert summary.hash_count == 1121
    assert summary.base_image == EXPECTED_BASE_IMAGE
    assert len(summary.lock_sha256) == 64


def test_autogluon_release_workflow_fails_closed_when_attestation_drifts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release = worker_validator.RELEASE_WORKFLOW_PATH.read_text(encoding="utf-8")
    drifted = tmp_path / "autogluon-worker-release.yml"
    drifted.write_text(
        release.replace("push-to-registry: true", "push-to-registry: false"),
        encoding="utf-8",
    )
    monkeypatch.setattr(worker_validator, "RELEASE_WORKFLOW_PATH", drifted)

    with pytest.raises(
        WorkerValidationError,
        match="AutoGluon release provenance controls changed: push-to-registry: true",
    ):
        validate_worker()
