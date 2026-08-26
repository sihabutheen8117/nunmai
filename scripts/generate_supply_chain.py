"""Generate and validate deterministic dependency inventory, license report, and SPDX SBOM."""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict, dataclass
from fnmatch import fnmatchcase
import hashlib
import json
from pathlib import Path
import re
import tomllib
from urllib.parse import quote


EXACT_PYTHON = re.compile(
    r"^(?P<name>[A-Za-z0-9_.-]+)(?:\[[^]]+\])?==(?P<version>[^\s;]+)$"
)
EXACT_NPM = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$")


class SupplyChainError(ValueError):
    pass


def normalize_python_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


@dataclass(frozen=True)
class Component:
    ecosystem: str
    name: str
    version: str
    license_expression: str
    direct: bool
    development: bool
    optional: bool
    download_location: str
    purl: str
    license_status: str = ""


def _read_json(path: Path) -> dict[str, object]:
    return json.loads(path.read_text(encoding="utf-8"))


def _parse_python_lock(path: Path) -> dict[str, str]:
    locked: dict[str, str] = {}
    for line_number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = EXACT_PYTHON.fullmatch(line)
        if match is None:
            raise SupplyChainError(
                f"requirements.lock:{line_number} is not an exact name==version pin"
            )
        name = normalize_python_name(match.group("name"))
        if name in locked:
            raise SupplyChainError(f"duplicate Python lock entry: {name}")
        locked[name] = match.group("version")
    if not locked:
        raise SupplyChainError("requirements.lock contains no packages")
    return locked


def _python_direct_dependencies(pyproject_path: Path) -> dict[str, str]:
    project = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))["project"]
    specifications = list(project.get("dependencies", []))
    for values in project.get("optional-dependencies", {}).values():
        specifications.extend(values)
    direct: dict[str, str] = {}
    for specification in specifications:
        match = EXACT_PYTHON.fullmatch(specification)
        if match is None:
            raise SupplyChainError(
                f"direct Python dependency is not exactly pinned: {specification}"
            )
        direct[normalize_python_name(match.group("name"))] = match.group("version")
    return direct


def _workspace_manifests(root: Path, root_manifest: dict[str, object]) -> list[Path]:
    paths = [root / "package.json"]
    for pattern in root_manifest.get("workspaces", []):
        for candidate in sorted(root.glob(pattern)):
            manifest = candidate / "package.json"
            if manifest.is_file():
                paths.append(manifest)
    return paths


def _npm_direct_dependencies(root: Path) -> dict[str, str]:
    root_manifest = _read_json(root / "package.json")
    direct: dict[str, str] = {}
    for manifest_path in _workspace_manifests(root, root_manifest):
        manifest = _read_json(manifest_path)
        for section in ("dependencies", "devDependencies"):
            for name, version in manifest.get(section, {}).items():
                if name.startswith("@nunmai/"):
                    continue
                if not isinstance(version, str) or EXACT_NPM.fullmatch(version) is None:
                    relative = manifest_path.relative_to(root)
                    raise SupplyChainError(
                        f"direct npm dependency is not exactly pinned in {relative}: "
                        f"{name}@{version}"
                    )
                previous = direct.get(name)
                if previous is not None and previous != version:
                    raise SupplyChainError(
                        f"direct npm dependency has conflicting pins: {name}"
                    )
                direct[name] = version
    return direct


def _npm_name_from_path(path: str) -> str:
    return path.rsplit("node_modules/", 1)[-1]


def _component_id(component: Component) -> str:
    digest = hashlib.sha256(component.purl.encode("utf-8")).hexdigest()[:16]
    safe_name = re.sub(r"[^A-Za-z0-9.-]+", "-", component.name).strip("-")
    return f"SPDXRef-Package-{component.ecosystem}-{safe_name}-{digest}"


def _exception_for(
    component: Component,
    exceptions: list[dict[str, object]],
) -> dict[str, object] | None:
    for exception in exceptions:
        if (
            exception["ecosystem"] == component.ecosystem
            and fnmatchcase(component.name, str(exception["name_pattern"]))
            and exception["version"] == component.version
            and exception["license_expression"] == component.license_expression
        ):
            return exception
    return None


def build_artifacts(root: Path) -> dict[str, dict[str, object]]:
    policy_path = root / "security" / "license-policy.json"
    policy = _read_json(policy_path)
    python_lock = _parse_python_lock(root / "requirements.lock")
    python_direct = _python_direct_dependencies(root / "pyproject.toml")
    npm_direct = _npm_direct_dependencies(root)
    npm_lock = _read_json(root / "package-lock.json")
    if npm_lock.get("lockfileVersion") != 3:
        raise SupplyChainError("package-lock.json must use lockfileVersion 3")

    for name, version in python_direct.items():
        if python_lock.get(name) != version:
            raise SupplyChainError(f"direct Python dependency is absent from lock: {name}=={version}")

    python_licenses = policy.get("python_license_expressions", {})
    if set(python_licenses) != set(python_lock):
        missing = sorted(set(python_lock).difference(python_licenses))
        stale = sorted(set(python_licenses).difference(python_lock))
        raise SupplyChainError(
            f"Python license inventory mismatch; missing={missing}, stale={stale}"
        )

    components: list[Component] = []
    for name, version in python_lock.items():
        components.append(
            Component(
                ecosystem="pypi",
                name=name,
                version=version,
                license_expression=str(python_licenses[name]),
                direct=name in python_direct,
                development=False,
                optional=False,
                download_location="NOASSERTION",
                purl=f"pkg:pypi/{quote(name, safe='')}@{quote(version, safe='')}",
            )
        )

    npm_packages = npm_lock.get("packages")
    if not isinstance(npm_packages, dict):
        raise SupplyChainError("package-lock.json packages table is missing")
    seen_npm: set[tuple[str, str]] = set()
    for path, package in sorted(npm_packages.items()):
        if "node_modules/" not in path or not isinstance(package, dict):
            continue
        name = _npm_name_from_path(path)
        if name.startswith("@nunmai/"):
            continue
        version = package.get("version")
        license_expression = package.get("license")
        if not isinstance(version, str) or not isinstance(license_expression, str):
            raise SupplyChainError(f"npm lock entry lacks version/license metadata: {path}")
        key = (name, version)
        if key in seen_npm:
            continue
        seen_npm.add(key)
        resolved = package.get("resolved", "NOASSERTION")
        if not isinstance(resolved, str) or not resolved:
            resolved = "NOASSERTION"
        components.append(
            Component(
                ecosystem="npm",
                name=name,
                version=version,
                license_expression=license_expression,
                direct=name in npm_direct,
                development=bool(package.get("dev", False)),
                optional=bool(package.get("optional", False)),
                download_location=resolved,
                purl=f"pkg:npm/{quote(name, safe='/')}@{quote(version, safe='')}",
            )
        )
    for name, version in npm_direct.items():
        if (name, version) not in seen_npm:
            raise SupplyChainError(f"direct npm dependency is absent from lock: {name}@{version}")

    allowed = set(policy.get("allowed_expressions", []))
    review_required = set(policy.get("review_required_expressions", []))
    blocked_markers = list(policy.get("blocked_license_markers", []))
    exceptions = list(policy.get("review_exceptions", []))
    matched_exception_indexes: set[int] = set()
    classified: list[Component] = []
    release_blockers: dict[tuple[str, str, str, str], dict[str, object]] = {}
    for component in components:
        expression = component.license_expression
        blocked = next((marker for marker in blocked_markers if marker in expression), None)
        if blocked is not None:
            raise SupplyChainError(
                f"blocked license marker {blocked!r}: {component.purl} declares {expression}"
            )
        if expression in allowed:
            status = "allowed"
        elif expression in review_required:
            exception = _exception_for(component, exceptions)
            if exception is None:
                raise SupplyChainError(
                    f"review-required dependency lacks a tracked exception: {component.purl}"
                )
            index = exceptions.index(exception)
            matched_exception_indexes.add(index)
            status = str(exception["status"])
            if bool(exception.get("release_blocking", True)):
                key = (
                    str(exception["ecosystem"]),
                    str(exception["name_pattern"]),
                    str(exception["version"]),
                    str(exception["license_expression"]),
                )
                release_blockers[key] = exception
        else:
            raise SupplyChainError(
                f"license expression has no policy decision: {component.purl} declares {expression}"
            )
        classified.append(Component(**{**asdict(component), "license_status": status}))

    stale_exceptions = [
        exceptions[index]
        for index in range(len(exceptions))
        if index not in matched_exception_indexes
    ]
    if stale_exceptions:
        names = [item["name_pattern"] for item in stale_exceptions]
        raise SupplyChainError(f"license policy contains stale review exceptions: {names}")

    classified.sort(key=lambda item: (item.ecosystem, item.name, item.version))
    inventory_components = [asdict(component) for component in classified]
    inventory = {
        "schema_version": "1.0.0",
        "policy_version": policy["policy_version"],
        "dependency_count": len(classified),
        "direct_dependency_count": sum(component.direct for component in classified),
        "components": inventory_components,
    }
    license_report = {
        "schema_version": "1.0.0",
        "policy_version": policy["policy_version"],
        "dependency_count": len(classified),
        "license_counts": dict(
            sorted(Counter(component.license_expression for component in classified).items())
        ),
        "status_counts": dict(
            sorted(Counter(component.license_status for component in classified).items())
        ),
        "release_ready": not release_blockers,
        "release_blockers": [release_blockers[key] for key in sorted(release_blockers)],
    }
    sbom = _build_spdx(root, policy, classified)
    return {
        "dependency-inventory.json": inventory,
        "license-report.json": license_report,
        "sbom.spdx.json": sbom,
    }


def _build_spdx(
    root: Path,
    policy: dict[str, object],
    components: list[Component],
) -> dict[str, object]:
    root_manifest = _read_json(root / "package.json")
    source_digest = hashlib.sha256()
    for path in (
        root / "requirements.lock",
        root / "package-lock.json",
        root / "security" / "license-policy.json",
    ):
        source_digest.update(path.read_bytes())
    namespace_digest = source_digest.hexdigest()
    root_id = "SPDXRef-Package-nunmai-platform"
    packages: list[dict[str, object]] = [
        {
            "SPDXID": root_id,
            "name": str(root_manifest["name"]),
            "versionInfo": str(root_manifest["version"]),
            "downloadLocation": "NONE",
            "filesAnalyzed": False,
            "licenseConcluded": "NOASSERTION",
            "licenseDeclared": "NOASSERTION",
            "copyrightText": "NOASSERTION",
            "primaryPackagePurpose": "APPLICATION",
        }
    ]
    relationships: list[dict[str, str]] = [
        {
            "spdxElementId": "SPDXRef-DOCUMENT",
            "relationshipType": "DESCRIBES",
            "relatedSpdxElement": root_id,
        }
    ]
    for component in components:
        component_id = _component_id(component)
        packages.append(
            {
                "SPDXID": component_id,
                "name": component.name,
                "versionInfo": component.version,
                "downloadLocation": component.download_location,
                "filesAnalyzed": False,
                "licenseConcluded": "NOASSERTION",
                "licenseDeclared": component.license_expression,
                "copyrightText": "NOASSERTION",
                "primaryPackagePurpose": "LIBRARY",
                "externalRefs": [
                    {
                        "referenceCategory": "PACKAGE-MANAGER",
                        "referenceType": "purl",
                        "referenceLocator": component.purl,
                    }
                ],
                "comment": (
                    f"lock ecosystem={component.ecosystem}; direct={str(component.direct).lower()}; "
                    f"development={str(component.development).lower()}; "
                    f"optional={str(component.optional).lower()}; "
                    f"license_status={component.license_status}"
                ),
            }
        )
        relationships.append(
            {
                "spdxElementId": root_id,
                "relationshipType": "DEPENDS_ON",
                "relatedSpdxElement": component_id,
            }
        )
    packages.sort(key=lambda item: str(item["SPDXID"]))
    relationships[1:] = sorted(
        relationships[1:], key=lambda item: item["relatedSpdxElement"]
    )
    return {
        "spdxVersion": "SPDX-2.3",
        "dataLicense": "CC0-1.0",
        "SPDXID": "SPDXRef-DOCUMENT",
        "name": f"nunmai-platform-{root_manifest['version']}-sbom",
        "documentNamespace": (
            "https://sbom.nunmai.invalid/spdx/nunmai-platform/"
            f"{root_manifest['version']}/{namespace_digest}"
        ),
        "creationInfo": {
            "created": policy["document_created"],
            "creators": ["Tool: Nunmai deterministic supply-chain generator v1"],
        },
        "packages": packages,
        "relationships": relationships,
    }


def _canonical(payload: dict[str, object]) -> str:
    return json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True) + "\n"


def write_or_check(root: Path, check: bool) -> None:
    output_directory = root / "security" / "generated"
    artifacts = build_artifacts(root)
    failures: list[str] = []
    for filename, payload in artifacts.items():
        path = output_directory / filename
        rendered = _canonical(payload)
        if check:
            if not path.is_file() or path.read_text(encoding="utf-8") != rendered:
                failures.append(filename)
        else:
            output_directory.mkdir(parents=True, exist_ok=True)
            path.write_text(rendered, encoding="utf-8")
            print(path)
    if failures:
        raise SystemExit(
            "generated supply-chain artifacts are missing or stale: " + ", ".join(failures)
        )
    report = artifacts["license-report.json"]
    print(
        f"Validated {report['dependency_count']} dependencies; "
        f"release_ready={str(report['release_ready']).lower()}"
    )


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    arguments = parser.parse_args()
    write_or_check(root, arguments.check)


if __name__ == "__main__":
    main()
