import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from nunmai_contracts.environment_topology import (
    EnvironmentKind,
    EnvironmentTopology,
    ServiceName,
)


DIRECTORY = Path("infra/environments")


def load(name: str) -> dict[str, object]:
    return json.loads((DIRECTORY / f"{name}.json").read_text(encoding="utf-8"))


def service(topology: EnvironmentTopology, name: ServiceName):
    return next(item for item in topology.services if item.name == name)


def test_all_environment_manifests_are_valid_and_named_completely() -> None:
    files = sorted(DIRECTORY.glob("*.json"))
    topologies = [
        EnvironmentTopology.model_validate_json(path.read_text(encoding="utf-8"))
        for path in files
    ]

    assert {path.name for path in files} == {
        "local.json",
        "staging.json",
        "production.json",
    }
    assert {topology.environment for topology in topologies} == set(EnvironmentKind)


def test_local_shortcuts_are_explicit_loopback_only_and_never_releasable() -> None:
    topology = EnvironmentTopology.model_validate(load("local"))

    assert topology.security.development_tenant_header_enabled is True
    assert topology.security.postgres_rls_forced is True
    assert topology.release.release_eligible is False
    assert service(topology, ServiceName.API).mode == "host_process"
    assert service(topology, ServiceName.POSTGRESQL).exposure == "host_loopback"
    assert service(topology, ServiceName.OBJECT_STORAGE).image == "chrislusf/seaweedfs:4.41"
    assert service(topology, ServiceName.ORCHESTRATOR).image == "dagster/dagster-k8s:1.13.15"
    assert (
        service(topology, ServiceName.MODEL_TRACKING).image
        == "ghcr.io/mlflow/mlflow:v3.15.1-full"
    )
    assert all(
        service(topology, name).enabled
        for name in (
            ServiceName.OBJECT_STORAGE,
            ServiceName.ORCHESTRATOR,
            ServiceName.MODEL_TRACKING,
        )
    )


def test_production_reference_is_secure_but_blocked_on_named_decisions() -> None:
    topology = EnvironmentTopology.model_validate(load("production"))

    assert topology.security.development_tenant_header_enabled is False
    assert topology.security.default_deny_network_policy is True
    assert topology.security.unrestricted_egress_allowed is False
    assert topology.release.release_eligible is False
    assert "region_and_residency_policy" in topology.release.open_decisions
    assert not any(
        rule.enabled and rule.destination_class == "llm_provider"
        for rule in topology.external_egress
    )


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        (
            lambda payload: payload["security"].update(
                {"development_tenant_header_enabled": True}
            ),
            "cannot enable development tenant headers",
        ),
        (
            lambda payload: payload["services"][1].update({"image": "nunmai-api:latest"}),
            "digest pinned",
        ),
        (
            lambda payload: payload["services"][4].update(
                {"exposure": "public_ingress"}
            ),
            "cannot have public ingress",
        ),
        (
            lambda payload: payload["security"].update(
                {"unrestricted_egress_allowed": True}
            ),
            "security controls are incomplete",
        ),
    ],
)
def test_cluster_topology_rejects_development_or_public_data_shortcuts(
    mutation,
    message: str,
) -> None:
    payload = load("production")
    mutation(payload)

    with pytest.raises(ValidationError, match=message):
        EnvironmentTopology.model_validate(payload)


def test_release_gate_rejects_unresolved_or_placeholder_production() -> None:
    payload = load("production")
    payload["release"]["release_eligible"] = True

    with pytest.raises(ValidationError, match="open decisions"):
        EnvironmentTopology.model_validate(payload)

    payload["release"]["open_decisions"] = []
    payload["security"]["signed_images_required"] = True
    payload["data_protection"].update(
        {
            "region": "approved-region-1",
            "residency_policy_reference": "policy://production/residency-v1",
            "backups_enabled": True,
            "restore_test_evidence_reference": "evidence://restore/2026-08-24",
        }
    )
    with pytest.raises(ValidationError, match="placeholder images"):
        EnvironmentTopology.model_validate(payload)


def test_topology_manifests_do_not_serialize_plaintext_secret_fields() -> None:
    forbidden = {"password", "token", "client_secret", "connection_string"}

    def keys(value: object) -> set[str]:
        if isinstance(value, dict):
            return set(value).union(*(keys(item) for item in value.values()))
        if isinstance(value, list):
            return set().union(*(keys(item) for item in value))
        return set()

    for environment in EnvironmentKind:
        assert not forbidden.intersection(keys(load(environment.value)))
