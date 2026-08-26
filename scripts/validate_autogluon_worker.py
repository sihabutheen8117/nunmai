"""Validate the isolated AutoGluon worker's reproducibility boundary."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
WORKER_ROOT = ROOT / "apps" / "worker" / "autogluon"
LOCK_PATH = WORKER_ROOT / "requirements.lock"
INPUT_PATH = WORKER_ROOT / "requirements.in"
DOCKERFILE_PATH = WORKER_ROOT / "Dockerfile"
DOCKERIGNORE_PATH = WORKER_ROOT / "Dockerfile.dockerignore"
FIXTURE_PATH = WORKER_ROOT / "acceptance_fixture.py"
MANIFEST_PATH = WORKER_ROOT / "runtime-manifest.json"
ADAPTER_ROOT = ROOT / "packages" / "python" / "nunmai_adapters"
CONTRACT_ROOT = ROOT / "packages" / "python" / "nunmai_contracts"
CI_WORKFLOW_PATH = ROOT / ".github" / "workflows" / "ci.yml"
RELEASE_WORKFLOW_PATH = (
    ROOT / ".github" / "workflows" / "autogluon-worker-release.yml"
)

EXPECTED_BASE_IMAGE = (
    "python:3.13.15-slim-bookworm@"
    "sha256:0f16c5d35fe6464ee471792ab3bb9116f911b65b3fbf10120c98d2bdc6332f48"
)
EXPECTED_PACKAGE_PINS = {
    "autogluon-common": "1.6.1",
    "autogluon-core": "1.6.1",
    "autogluon-features": "1.6.1",
    "autogluon-tabular": "1.6.1",
    "catboost": "1.2.10",
    "lightgbm": "4.7.0",
    "msgpack": "1.2.1",
    "pydantic": "2.13.4",
    "xgboost-cpu": "3.3.0",
}
REQUIREMENT_PATTERN = re.compile(
    r"^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)==(?P<version>[^\s;]+)(?P<options>.*)$"
)
HASH_PATTERN = re.compile(r"--hash=sha256:([0-9a-f]{64})(?:\s|$)")


class WorkerValidationError(RuntimeError):
    """Raised when the checked-in worker boundary is not reproducible."""


@dataclass(frozen=True, slots=True)
class WorkerValidationSummary:
    package_count: int
    hash_count: int
    lock_sha256: str
    base_image: str


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _python_tree_sha256(root: Path) -> str:
    digest = hashlib.sha256()
    paths = sorted(path for path in root.rglob("*.py") if path.is_file())
    if not paths:
        raise WorkerValidationError(f"worker source tree is empty: {root.name}")
    for path in paths:
        digest.update(path.relative_to(root).as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def _logical_requirements(path: Path) -> list[str]:
    requirements: list[str] = []
    current = ""
    for raw_line in path.read_text(encoding="utf-8").splitlines():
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
        raise WorkerValidationError("requirements.lock ends with a continuation")
    return requirements


def _validate_lock() -> tuple[dict[str, str], int]:
    packages: dict[str, str] = {}
    hash_count = 0
    for requirement in _logical_requirements(LOCK_PATH):
        lowered = requirement.lower()
        if " @ " in lowered or "git+" in lowered or "--editable" in lowered:
            raise WorkerValidationError("requirements.lock contains a mutable source")
        matched = REQUIREMENT_PATTERN.fullmatch(requirement)
        if matched is None:
            raise WorkerValidationError(f"invalid locked requirement: {requirement}")
        name = matched.group("name").lower().replace("_", "-")
        if name in packages:
            raise WorkerValidationError(f"duplicate locked package: {name}")
        hashes = HASH_PATTERN.findall(matched.group("options"))
        if not hashes:
            raise WorkerValidationError(f"locked package has no SHA-256 hash: {name}")
        packages[name] = matched.group("version")
        hash_count += len(hashes)
    if not packages:
        raise WorkerValidationError("requirements.lock contains no packages")
    for name, version in EXPECTED_PACKAGE_PINS.items():
        if packages.get(name) != version:
            raise WorkerValidationError(
                f"required package pin mismatch: {name}=={version}"
            )
    return packages, hash_count


def _validate_direct_inputs() -> None:
    requirements = {
        line.strip()
        for line in INPUT_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }
    expected = {
        "autogluon.tabular[catboost,lightgbm,xgboost]==1.6.1",
        "msgpack==1.2.1",
        "pydantic==2.13.4",
    }
    if requirements != expected:
        raise WorkerValidationError("requirements.in direct inputs changed")


def _validate_dockerfile() -> str:
    dockerfile = DOCKERFILE_PATH.read_text(encoding="utf-8")
    first_line = dockerfile.splitlines()[0]
    if first_line != f"FROM {EXPECTED_BASE_IMAGE}":
        raise WorkerValidationError("worker base image is not the approved digest")
    required_fragments = (
        "--only-binary=:all:",
        "--require-hashes",
        "python -m pip check",
        "python -m pip uninstall --yes pip",
        "u.find_spec('pip') is None",
        "u.find_spec('setuptools') is None",
        "u.find_spec('wheel') is None",
        "scikit_learn.libs",
        "/usr/local/lib/libgomp.so.1",
        "LD_LIBRARY_PATH=/usr/local/lib",
        "USER 10001:10001",
        "PYTHONHASHSEED=0",
        "requirements.lock",
        "acceptance_fixture.py",
    )
    missing = [fragment for fragment in required_fragments if fragment not in dockerfile]
    if missing:
        raise WorkerValidationError(
            "worker Dockerfile is missing policy controls: " + ", ".join(missing)
        )
    forbidden = (":latest", "curl ", "wget ", "ADD http://", "ADD https://")
    present = [fragment for fragment in forbidden if fragment in dockerfile]
    if present:
        raise WorkerValidationError(
            "worker Dockerfile contains forbidden mutable input: " + ", ".join(present)
        )
    return EXPECTED_BASE_IMAGE


def _validate_adapter() -> None:
    source = (ADAPTER_ROOT / "autogluon_candidate.py").read_text(encoding="utf-8")
    required_fragments = (
        'supported_engine_version = "1.6.1"',
        '"GBM": "seed"',
        '"CAT": "random_seed"',
        '"XGB": "seed"',
        "clone_for_deployment(",
    )
    missing = [fragment for fragment in required_fragments if fragment not in source]
    if missing:
        raise WorkerValidationError(
            "AutoGluon adapter contract changed: " + ", ".join(missing)
        )


def _validate_workflows() -> None:
    ci = CI_WORKFLOW_PATH.read_text(encoding="utf-8")
    release = RELEASE_WORKFLOW_PATH.read_text(encoding="utf-8")
    trivy_pin = (
        "aquasecurity/trivy-action@"
        "ed142fd0673e97e23eac54620cfb913e5ce36c25"
    )
    ci_fragments = (
        "autogluon-worker:",
        "python scripts/validate_autogluon_worker.py",
        "apps/worker/autogluon/Dockerfile",
        "docker run --rm --network none --cpus 2 --memory 4g",
        "autogluon-acceptance.jsonl",
        "retention-days: 14",
    )
    missing_ci = [fragment for fragment in ci_fragments if fragment not in ci]
    if missing_ci:
        raise WorkerValidationError(
            "AutoGluon CI controls changed: " + ", ".join(missing_ci)
        )
    release_fragments = (
        "autogluon-worker-v*",
        "id-token: write",
        "packages: write",
        "attestations: write",
        "artifact-metadata: write",
        "actions/checkout@df4cb1c069e1874edd31b4311f1884172cec0e10",
        "docker/login-action@af1e73f918a031802d376d3c8bbc3fe56130a9b0",
        "docker/build-push-action@263435318d21b8e681c14492fe198d362a7d2c83",
        trivy_pin,
        "sigstore/cosign-installer@6f9f17788090df1f26f669e9d70d6ae9567deba6",
        "apps/worker/autogluon/Dockerfile",
        "provenance: mode=max",
        "sbom: true",
        "steps.push.outputs.digest",
        "docker run --rm --network none --cpus 2 --memory 4g",
        "autogluon-release-acceptance.jsonl",
        "autogluon-release-sbom.cdx.json",
        "autogluon-release-vulnerabilities.json",
        "severity: HIGH,CRITICAL",
        'exit-code: "1"',
        "cosign sign --yes",
        "cosign verify --output json",
        "autogluon-worker-release.yml@",
        "actions/attest@1e69f48acb82d1966a394da916b4c1698aa569d6",
        "push-to-registry: true",
        "autogluon-release-signature.json",
        "actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02",
        "retention-days: 90",
    )
    missing_release = [
        fragment for fragment in release_fragments if fragment not in release
    ]
    if missing_release:
        raise WorkerValidationError(
            "AutoGluon release provenance controls changed: "
            + ", ".join(missing_release)
        )


def _validate_manifest(package_count: int, hash_count: int) -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    if manifest.get("schema_version") != "1.0.0":
        raise WorkerValidationError("runtime manifest schema version is unsupported")
    if manifest.get("engine") != {
        "distribution": "autogluon.tabular",
        "version": "1.6.1",
    }:
        raise WorkerValidationError("runtime manifest engine pin changed")
    target = manifest.get("target")
    if target != {
        "container_platform": "linux/amd64",
        "python_version": "3.13.15",
        "base_image": EXPECTED_BASE_IMAGE,
    }:
        raise WorkerValidationError("runtime manifest target changed")
    lock = manifest.get("lock")
    if not isinstance(lock, dict):
        raise WorkerValidationError("runtime manifest lock evidence is missing")
    expected_lock = {
        "resolver": "uv 0.12.5",
        "package_count": package_count,
        "sha256_hash_count": hash_count,
    }
    for key, value in expected_lock.items():
        if lock.get(key) != value:
            raise WorkerValidationError(f"runtime manifest lock field changed: {key}")
    artifact_hashes = manifest.get("artifact_sha256")
    expected_hashes = {
        "requirements.in": _sha256(INPUT_PATH),
        "requirements.lock": _sha256(LOCK_PATH),
        "Dockerfile": _sha256(DOCKERFILE_PATH),
        "Dockerfile.dockerignore": _sha256(DOCKERIGNORE_PATH),
        "acceptance_fixture.py": _sha256(FIXTURE_PATH),
        "packages/python/nunmai_adapters": _python_tree_sha256(ADAPTER_ROOT),
        "packages/python/nunmai_contracts": _python_tree_sha256(CONTRACT_ROOT),
    }
    if artifact_hashes != expected_hashes:
        raise WorkerValidationError("runtime manifest artifact hashes are stale")
    release_gate = manifest.get("release_gate")
    if not isinstance(release_gate, dict) or release_gate.get("eligible") is not False:
        raise WorkerValidationError("unverified worker must remain release-ineligible")
    open_requirements = release_gate.get("open_requirements")
    if not isinstance(open_requirements, list) or not open_requirements:
        raise WorkerValidationError("runtime manifest release blockers are missing")


def validate_worker() -> WorkerValidationSummary:
    """Validate all immutable worker inputs and return compact evidence."""

    for path in (
        LOCK_PATH,
        INPUT_PATH,
        DOCKERFILE_PATH,
        DOCKERIGNORE_PATH,
        FIXTURE_PATH,
        MANIFEST_PATH,
        CI_WORKFLOW_PATH,
        RELEASE_WORKFLOW_PATH,
    ):
        if not path.is_file():
            raise WorkerValidationError(f"worker artifact is missing: {path.name}")
    packages, hash_count = _validate_lock()
    _validate_direct_inputs()
    base_image = _validate_dockerfile()
    _validate_adapter()
    _validate_workflows()
    _validate_manifest(len(packages), hash_count)
    return WorkerValidationSummary(
        package_count=len(packages),
        hash_count=hash_count,
        lock_sha256=_sha256(LOCK_PATH),
        base_image=base_image,
    )


def main() -> None:
    summary = validate_worker()
    print(
        "Validated isolated AutoGluon worker: "
        f"{summary.package_count} exact packages, "
        f"{summary.hash_count} SHA-256 hashes, "
        f"lock {summary.lock_sha256}"
    )


if __name__ == "__main__":
    main()
