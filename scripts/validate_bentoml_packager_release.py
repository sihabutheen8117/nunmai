"""Validate the fail-closed release path for the real BentoML CLI packager."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
LOCK_PATH = ROOT / "apps" / "worker" / "dagster_batch" / "requirements.lock"
BUILD_FIXTURE_PATH = (
    ROOT / "apps" / "worker" / "dagster_batch" / "packager_acceptance_fixture.py"
)
IMAGE_FIXTURE_PATH = (
    ROOT / "apps" / "worker" / "dagster_batch" / "packager_image_acceptance.py"
)
ADAPTER_PATH = ROOT / "packages" / "python" / "nunmai_adapters" / "bentoml_package.py"
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "bentoml-packager-release.yml"

EXPECTED_PINS = {
    "autogluon-tabular": "1.6.1",
    "bentoml": "1.4.39",
}
REQUIREMENT_PATTERN = re.compile(
    r"^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)==(?P<version>[^\s;]+)"
)


class PackagerReleaseValidationError(RuntimeError):
    """Raised when a checked-in packager release control drifts."""


@dataclass(frozen=True, slots=True)
class PackagerReleaseValidationSummary:
    package_count: int
    lock_sha256: str
    workflow_sha256: str


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _logical_requirements() -> list[str]:
    requirements: list[str] = []
    current = ""
    for raw_line in LOCK_PATH.read_text(encoding="utf-8").splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        continued = stripped.endswith("\\")
        fragment = stripped[:-1].strip() if continued else stripped
        current = f"{current} {fragment}".strip()
        if not continued:
            requirements.append(current)
            current = ""
    if current:
        raise PackagerReleaseValidationError("packager lock ends with a continuation")
    return requirements


def _validate_lock() -> int:
    packages: dict[str, str] = {}
    for requirement in _logical_requirements():
        match = REQUIREMENT_PATTERN.match(requirement)
        if match is None or "--hash=sha256:" not in requirement:
            raise PackagerReleaseValidationError("packager lock is not hash complete")
        name = match.group("name").lower().replace("_", "-")
        packages[name] = match.group("version")
    if any(packages.get(name) != version for name, version in EXPECTED_PINS.items()):
        raise PackagerReleaseValidationError("packager engine pins changed")
    return len(packages)


def _require_fragments(label: str, source: str, fragments: tuple[str, ...]) -> None:
    missing = [fragment for fragment in fragments if fragment not in source]
    if missing:
        raise PackagerReleaseValidationError(
            f"{label} controls changed: " + ", ".join(missing)
        )


def _validate_sources() -> None:
    adapter = ADAPTER_PATH.read_text(encoding="utf-8")
    build_fixture = BUILD_FIXTURE_PATH.read_text(encoding="utf-8")
    image_fixture = IMAGE_FIXTURE_PATH.read_text(encoding="utf-8")
    _require_fragments(
        "BentoML adapter",
        adapter,
        (
            "class BentoMLCliPackager",
            'supported_version = "1.4.39"',
            '"containerize"',
            '"--platform"',
            '"linux/amd64"',
            '"--iidfile"',
            "bentoml_dependency_lock_missing",
        ),
    )
    _require_fragments(
        "packager build acceptance",
        build_fixture,
        (
            "BentoMLCliPackager().build_and_verify",
            "np.allclose(result.packaged_features",
            "result.packaged_probabilities",
            '"expected_positive_probabilities"',
            '"production_traffic_authorized": False',
            'os.environ.get("GITHUB_OUTPUT")',
        ),
    )
    _require_fragments(
        "packager image acceptance",
        image_fixture,
        (
            '"http://127.0.0.1:3000/v1/readyz"',
            '"http://127.0.0.1:3000/v1/predict"',
            '"production_traffic_authorized": False',
            '"network": "none"',
        ),
    )


def _validate_workflow() -> None:
    workflow = WORKFLOW_PATH.read_text(encoding="utf-8")
    forbidden = (
        "/var/run/docker.sock",
        "--privileged",
        "bentoml-packager-probe.json\n            bentoml-packager-release-image.txt",
    )
    present = [fragment for fragment in forbidden if fragment in workflow]
    if present:
        raise PackagerReleaseValidationError(
            "packager release contains unsafe or retained probe input: "
            + ", ".join(present)
        )
    _require_fragments(
        "packager release",
        workflow,
        (
            "bentoml-packager-v*",
            "id-token: write",
            "packages: write",
            "attestations: write",
            "artifact-metadata: write",
            "actions/checkout@df4cb1c069e1874edd31b4311f1884172cec0e10",
            "actions/setup-python@42375524e23c412d93fb67b49958b491fce71c38",
            "docker/login-action@af1e73f918a031802d376d3c8bbc3fe56130a9b0",
            "--only-binary=:all: --require-hashes",
            "packager_acceptance_fixture.py",
            "steps.package.outputs.local_image_id",
            "steps.publish.outputs.digest",
            "docker run -d --network none --cpus 2 --memory 4g",
            "packager_image_acceptance.py",
            "severity: HIGH,CRITICAL",
            'exit-code: "1"',
            "cosign sign --yes",
            "cosign verify --output json",
            "bentoml-packager-release.yml@",
            "actions/attest@1e69f48acb82d1966a394da916b4c1698aa569d6",
            "push-to-registry: true",
            "actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02",
            "rm -f bentoml-packager-probe.json",
            "retention-days: 90",
        ),
    )
def validate_packager_release() -> PackagerReleaseValidationSummary:
    for path in (
        LOCK_PATH,
        BUILD_FIXTURE_PATH,
        IMAGE_FIXTURE_PATH,
        ADAPTER_PATH,
        WORKFLOW_PATH,
    ):
        if not path.is_file():
            raise PackagerReleaseValidationError(
                f"packager release artifact is missing: {path.name}"
            )
    package_count = _validate_lock()
    _validate_sources()
    _validate_workflow()
    return PackagerReleaseValidationSummary(
        package_count=package_count,
        lock_sha256=_sha256(LOCK_PATH),
        workflow_sha256=_sha256(WORKFLOW_PATH),
    )


def main() -> None:
    summary = validate_packager_release()
    print(
        "Validated BentoML CLI packager release path: "
        f"{summary.package_count} exact packages, "
        f"lock {summary.lock_sha256}, workflow {summary.workflow_sha256}"
    )


if __name__ == "__main__":
    main()
