"""Static acceptance tests for the isolated Evidently worker runtime."""

from pathlib import Path

import pytest

import scripts.validate_evidently_worker as worker_validator
from scripts.validate_evidently_worker import (
    EXPECTED_BASE_IMAGE,
    WorkerValidationError,
    validate_worker,
)


def test_evidently_worker_boundary_is_reproducible() -> None:
    summary = validate_worker()

    assert summary.package_count == 77
    assert summary.hash_count == 1698
    assert summary.base_image == EXPECTED_BASE_IMAGE
    assert len(summary.lock_sha256) == 64


def test_evidently_release_workflow_fails_closed_when_signature_evidence_drifts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release = worker_validator.RELEASE_WORKFLOW_PATH.read_text(encoding="utf-8")
    drifted = tmp_path / "evidently-worker-release.yml"
    drifted.write_text(
        release.replace(
            "evidently-release-signature.json",
            "evidently-release-signature-missing.json",
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(worker_validator, "RELEASE_WORKFLOW_PATH", drifted)

    with pytest.raises(
        WorkerValidationError,
        match="Evidently release provenance controls changed: evidently-release-signature.json",
    ):
        validate_worker()
