import json
from pathlib import Path
import shutil
from urllib.parse import urlsplit

import pytest

from scripts.generate_supply_chain import (
    SupplyChainError,
    build_artifacts,
    write_or_check,
)


ROOT = Path(__file__).resolve().parents[2]


def copy_inputs(destination: Path) -> Path:
    for name in ("requirements.lock", "pyproject.toml", "package.json", "package-lock.json"):
        shutil.copy2(ROOT / name, destination / name)
    for relative in (
        Path("apps/web/package.json"),
        Path("packages/typescript/api-client/package.json"),
        Path("security/license-policy.json"),
    ):
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, target)
    return destination


def test_generated_supply_chain_artifacts_are_current() -> None:
    write_or_check(ROOT, check=True)


def test_inventory_covers_both_locks_and_all_direct_dependencies() -> None:
    artifacts = build_artifacts(ROOT)
    inventory = artifacts["dependency-inventory.json"]
    components = inventory["components"]

    assert inventory["dependency_count"] == 123
    assert inventory["direct_dependency_count"] == 16
    assert {item["ecosystem"] for item in components} == {"npm", "pypi"}
    assert all(item["version"] and item["license_expression"] for item in components)
    assert all(item["license_status"] for item in components)


def test_license_report_tracks_reviews_and_blocks_release_without_failing_ci() -> None:
    report = build_artifacts(ROOT)["license-report.json"]

    assert report["status_counts"] == {
        "allowed": 106,
        "pending_legal_review": 17,
    }
    assert report["release_ready"] is False
    assert len(report["release_blockers"]) == 5
    assert {item["owner_role"] for item in report["release_blockers"]} == {
        "release_owner"
    }


def test_spdx_document_has_unique_packages_purls_and_relationships() -> None:
    sbom = build_artifacts(ROOT)["sbom.spdx.json"]
    packages = sbom["packages"]
    relationships = sbom["relationships"]

    assert sbom["spdxVersion"] == "SPDX-2.3"
    assert sbom["dataLicense"] == "CC0-1.0"
    assert len(packages) == 124
    assert len({item["SPDXID"] for item in packages}) == len(packages)
    dependency_packages = [
        item for item in packages if item["SPDXID"] != "SPDXRef-Package-nunmai-platform"
    ]
    purls = [item["externalRefs"][0]["referenceLocator"] for item in dependency_packages]
    assert len(set(purls)) == 123
    assert relationships[0]["relationshipType"] == "DESCRIBES"
    assert sum(item["relationshipType"] == "DEPENDS_ON" for item in relationships) == 123


def test_sbom_download_locations_never_contain_credentials() -> None:
    packages = build_artifacts(ROOT)["sbom.spdx.json"]["packages"]
    for package in packages:
        location = package["downloadLocation"]
        if location in {"NONE", "NOASSERTION"}:
            continue
        parsed = urlsplit(location)
        assert parsed.username is None
        assert parsed.password is None


def test_unknown_python_lock_entry_fails_closed(tmp_path: Path) -> None:
    root = copy_inputs(tmp_path)
    lock = root / "requirements.lock"
    lock.write_text(lock.read_text(encoding="utf-8") + "unknown-package==1.2.3\n", encoding="utf-8")

    with pytest.raises(SupplyChainError, match="license inventory mismatch"):
        build_artifacts(root)


def test_unpinned_direct_npm_dependency_is_rejected(tmp_path: Path) -> None:
    root = copy_inputs(tmp_path)
    manifest_path = root / "apps" / "web" / "package.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["dependencies"]["react"] = "^19.0.0"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(SupplyChainError, match="not exactly pinned"):
        build_artifacts(root)


def test_blocked_or_unrecognized_license_is_rejected(tmp_path: Path) -> None:
    root = copy_inputs(tmp_path)
    lock_path = root / "package-lock.json"
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    lock["packages"]["node_modules/react"]["license"] = "AGPL-3.0-only"
    lock_path.write_text(json.dumps(lock), encoding="utf-8")

    with pytest.raises(SupplyChainError, match="blocked license marker"):
        build_artifacts(root)


def test_review_required_license_needs_exact_tracked_exception(tmp_path: Path) -> None:
    root = copy_inputs(tmp_path)
    policy_path = root / "security" / "license-policy.json"
    policy = json.loads(policy_path.read_text(encoding="utf-8"))
    policy["review_exceptions"] = [
        item
        for item in policy["review_exceptions"]
        if item["name_pattern"] != "caniuse-lite"
    ]
    policy_path.write_text(json.dumps(policy), encoding="utf-8")

    with pytest.raises(SupplyChainError, match="lacks a tracked exception"):
        build_artifacts(root)
