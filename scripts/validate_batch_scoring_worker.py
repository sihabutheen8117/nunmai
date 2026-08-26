"""Validate the isolated durable batch-scoring worker boundary."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
WORKER_ROOT = ROOT / "apps" / "worker" / "dagster_batch"
LOCK_PATH = WORKER_ROOT / "requirements.lock"
INPUT_PATH = WORKER_ROOT / "requirements.in"
DOCKERFILE_PATH = WORKER_ROOT / "Dockerfile"
DOCKERIGNORE_PATH = WORKER_ROOT / "Dockerfile.dockerignore"
FIXTURE_PATH = WORKER_ROOT / "acceptance_fixture.py"
DURABLE_FIXTURE_PATH = WORKER_ROOT / "durable_acceptance_fixture.py"
DEFINITIONS_PATH = WORKER_ROOT / "nunmai_batch_worker" / "definitions.py"
MANIFEST_PATH = WORKER_ROOT / "runtime-manifest.json"
ADAPTER_ROOT = ROOT / "packages" / "python" / "nunmai_adapters"
CONTRACT_ROOT = ROOT / "packages" / "python" / "nunmai_contracts"
API_ROOT = ROOT / "apps" / "api" / "nunmai_api"
CI_WORKFLOW_PATH = ROOT / ".github" / "workflows" / "ci.yml"
RELEASE_WORKFLOW_PATH = (
    ROOT / ".github" / "workflows" / "batch-scoring-worker-release.yml"
)

EXPECTED_BASE_IMAGE = (
    "python:3.13.15-slim-bookworm@"
    "sha256:0f16c5d35fe6464ee471792ab3bb9116f911b65b3fbf10120c98d2bdc6332f48"
)
EXPECTED_PACKAGE_PINS = {
    "autogluon-tabular": "1.6.1",
    "bentoml": "1.4.39",
    "catboost": "1.2.10",
    "dagster": "1.13.15",
    "dagster-postgres": "0.29.15",
    "lightgbm": "4.7.0",
    "msgpack": "1.2.1",
    "psycopg": "3.3.4",
    "psycopg-binary": "3.3.4",
    "pyarrow": "24.0.0",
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
        "bentoml==1.4.39",
        "dagster==1.13.15",
        "dagster-postgres==0.29.15",
        "msgpack==1.2.1",
        "psycopg[binary]==3.3.4",
        "pydantic==2.13.4",
    }
    if requirements != expected:
        raise WorkerValidationError("requirements.in direct inputs changed")


def _validate_dockerfile() -> str:
    dockerfile = DOCKERFILE_PATH.read_text(encoding="utf-8")
    if dockerfile.splitlines()[0] != f"FROM {EXPECTED_BASE_IMAGE}":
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
        "import lightgbm; assert lightgbm.__version__ == '4.7.0'",
        "USER 10001:10001",
        "PYTHONHASHSEED=0",
        "requirements.lock",
        "acceptance_fixture.py",
        "durable_acceptance_fixture.py",
        "nunmai_batch_worker.definitions",
        'EXPOSE 4000',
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


def _validate_runtime_contract() -> None:
    definitions = DEFINITIONS_PATH.read_text(encoding="utf-8")
    fixture = FIXTURE_PATH.read_text(encoding="utf-8")
    durable_fixture = DURABLE_FIXTURE_PATH.read_text(encoding="utf-8")
    required_definitions = (
        '@dg.job(name="nunmai_batch_prediction")',
        'BatchOrchestrationCommand.model_validate',
        'coordinator.execute_attempt',
    )
    required_fixture = (
        'BentoMLPackageBatchRuntime().predict',
        'service:NunmaiModelService',
        'http://127.0.0.1:3000/v1/predict',
        'defs.get_job_def("nunmai_batch_prediction")',
    )
    required_durable_fixture = (
        "DagsterGraphQLBatchOrchestrator",
        "BatchExecutionCoordinator",
        "PostgresRepository",
        'job.state.value != "succeeded"',
        '"production_traffic_authorized"',
    )
    missing = [
        fragment
        for fragment in (
            *required_definitions,
            *required_fixture,
            *required_durable_fixture,
        )
        if fragment not in definitions
        and fragment not in fixture
        and fragment not in durable_fixture
    ]
    if missing:
        raise WorkerValidationError(
            "batch-scoring runtime contract changed: " + ", ".join(missing)
        )


def _validate_workflows() -> None:
    ci = CI_WORKFLOW_PATH.read_text(encoding="utf-8")
    release = RELEASE_WORKFLOW_PATH.read_text(encoding="utf-8")
    trivy_pin = (
        "aquasecurity/trivy-action@"
        "ed142fd0673e97e23eac54620cfb913e5ce36c25"
    )
    ci_fragments = (
        "batch-scoring-worker:",
        "python scripts/validate_batch_scoring_worker.py",
        "apps/worker/dagster_batch/Dockerfile",
        "docker run --rm --network none --cpus 2 --memory 4g",
        "acceptance_fixture.py",
        "batch-scoring-worker-sbom.cdx.json",
        trivy_pin,
        "severity: HIGH,CRITICAL",
        'exit-code: "1"',
    )
    missing_ci = [fragment for fragment in ci_fragments if fragment not in ci]
    if missing_ci:
        raise WorkerValidationError(
            "batch-scoring CI controls changed: " + ", ".join(missing_ci)
        )
    release_fragments = (
        "batch-scoring-worker-v*",
        "id-token: write",
        "packages: write",
        "attestations: write",
        "artifact-metadata: write",
        "actions/checkout@df4cb1c069e1874edd31b4311f1884172cec0e10",
        "docker/login-action@af1e73f918a031802d376d3c8bbc3fe56130a9b0",
        "docker/build-push-action@263435318d21b8e681c14492fe198d362a7d2c83",
        trivy_pin,
        "sigstore/cosign-installer@6f9f17788090df1f26f669e9d70d6ae9567deba6",
        "apps/worker/dagster_batch/Dockerfile",
        "provenance: mode=max",
        "sbom: true",
        "steps.push.outputs.digest",
        "docker run --rm --network none --cpus 2 --memory 4g",
        "acceptance_fixture.py",
        "batch-scoring-release-sbom.cdx.json",
        "batch-scoring-release-vulnerabilities.json",
        "severity: HIGH,CRITICAL",
        'exit-code: "1"',
        "cosign sign --yes",
        "cosign verify --output json",
        "batch-scoring-worker-release.yml@",
        "actions/attest@1e69f48acb82d1966a394da916b4c1698aa569d6",
        "push-to-registry: true",
        "batch-scoring-release-signature.json",
        "actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02",
        "retention-days: 90",
    )
    missing_release = [
        fragment for fragment in release_fragments if fragment not in release
    ]
    if missing_release:
        raise WorkerValidationError(
            "batch-scoring release provenance controls changed: "
            + ", ".join(missing_release)
        )


def _validate_manifest(package_count: int, hash_count: int) -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    if manifest.get("schema_version") != "1.0.0":
        raise WorkerValidationError("runtime manifest schema version is unsupported")
    if manifest.get("engines") != {
        "autogluon.tabular": "1.6.1",
        "bentoml": "1.4.39",
        "dagster": "1.13.15",
        "psycopg": "3.3.4",
    }:
        raise WorkerValidationError("runtime manifest engine pins changed")
    if manifest.get("target") != {
        "container_platform": "linux/amd64",
        "python_version": "3.13.15",
        "base_image": EXPECTED_BASE_IMAGE,
    }:
        raise WorkerValidationError("runtime manifest target changed")
    lock = manifest.get("lock")
    expected_lock = {
        "resolver": "uv 0.12.5",
        "package_count": package_count,
        "sha256_hash_count": hash_count,
        "sha256": _sha256(LOCK_PATH),
    }
    if lock != expected_lock:
        raise WorkerValidationError("runtime manifest lock evidence is stale")
    expected_hashes = {
        "requirements.in": _sha256(INPUT_PATH),
        "requirements.lock": _sha256(LOCK_PATH),
        "Dockerfile": _sha256(DOCKERFILE_PATH),
        "Dockerfile.dockerignore": _sha256(DOCKERIGNORE_PATH),
        "acceptance_fixture.py": _sha256(FIXTURE_PATH),
        "durable_acceptance_fixture.py": _sha256(DURABLE_FIXTURE_PATH),
        "nunmai_batch_worker/definitions.py": _sha256(DEFINITIONS_PATH),
        "apps/api/nunmai_api": _python_tree_sha256(API_ROOT),
        "packages/python/nunmai_adapters": _python_tree_sha256(ADAPTER_ROOT),
        "packages/python/nunmai_contracts": _python_tree_sha256(CONTRACT_ROOT),
    }
    if manifest.get("artifact_sha256") != expected_hashes:
        raise WorkerValidationError("runtime manifest artifact hashes are stale")
    acceptance = manifest.get("acceptance")
    if acceptance != {
        "dagster_job": "nunmai_batch_prediction",
        "batch_runtime": "bentoml_package",
        "http_route": "/v1/predict",
        "probability_tolerance": 1e-12,
    }:
        raise WorkerValidationError("runtime manifest acceptance contract changed")
    release_gate = manifest.get("release_gate")
    if not isinstance(release_gate, dict) or release_gate.get("eligible") is not False:
        raise WorkerValidationError("unverified worker must remain release-ineligible")
    blockers = release_gate.get("open_requirements")
    if not isinstance(blockers, list) or not blockers:
        raise WorkerValidationError("runtime manifest release blockers are missing")


def validate_worker() -> WorkerValidationSummary:
    for path in (
        LOCK_PATH,
        INPUT_PATH,
        DOCKERFILE_PATH,
        DOCKERIGNORE_PATH,
        FIXTURE_PATH,
        DURABLE_FIXTURE_PATH,
        DEFINITIONS_PATH,
        MANIFEST_PATH,
        CI_WORKFLOW_PATH,
        RELEASE_WORKFLOW_PATH,
    ):
        if not path.is_file():
            raise WorkerValidationError(f"worker artifact is missing: {path.name}")
    packages, hash_count = _validate_lock()
    _validate_direct_inputs()
    base_image = _validate_dockerfile()
    _validate_runtime_contract()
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
        "Validated isolated batch-scoring worker: "
        f"{summary.package_count} exact packages, "
        f"{summary.hash_count} SHA-256 hashes, "
        f"lock {summary.lock_sha256}"
    )


if __name__ == "__main__":
    main()
