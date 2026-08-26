from pathlib import Path

import pytest

import scripts.validate_bentoml_packager_release as packager_validator
from scripts.validate_bentoml_packager_release import (
    PackagerReleaseValidationError,
    validate_packager_release,
)


def test_bentoml_cli_packager_release_path_is_fail_closed() -> None:
    summary = validate_packager_release()

    assert summary.package_count == 130
    assert len(summary.lock_sha256) == 64
    assert len(summary.workflow_sha256) == 64


def test_packager_acceptance_fixtures_compile() -> None:
    for path in (
        packager_validator.BUILD_FIXTURE_PATH,
        packager_validator.IMAGE_FIXTURE_PATH,
    ):
        compile(path.read_text(encoding="utf-8"), str(path), "exec")


def test_packager_release_rejects_host_docker_socket_mount(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = packager_validator.WORKFLOW_PATH.read_text(encoding="utf-8")
    drifted = tmp_path / "bentoml-packager-release.yml"
    drifted.write_text(
        source.replace(
            "docker run -d --network none",
            "docker run -v /var/run/docker.sock:/var/run/docker.sock -d --network none",
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(packager_validator, "WORKFLOW_PATH", drifted)

    with pytest.raises(
        PackagerReleaseValidationError,
        match="packager release contains unsafe",
    ):
        validate_packager_release()


def test_packager_release_rejects_signature_verification_drift(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = packager_validator.WORKFLOW_PATH.read_text(encoding="utf-8")
    drifted = tmp_path / "bentoml-packager-release.yml"
    drifted.write_text(
        source.replace("cosign verify --output json", "cosign inspect"),
        encoding="utf-8",
    )
    monkeypatch.setattr(packager_validator, "WORKFLOW_PATH", drifted)

    with pytest.raises(
        PackagerReleaseValidationError,
        match="packager release controls changed: cosign verify",
    ):
        validate_packager_release()
