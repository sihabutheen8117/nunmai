import json
from pathlib import Path

import yaml


COMPOSE_PATH = Path("infra/compose/docker-compose.yml")


def load_compose() -> dict[str, object]:
    return yaml.safe_load(COMPOSE_PATH.read_text(encoding="utf-8"))


def test_local_profile_has_minimal_dependencies_and_isolated_batch_worker() -> None:
    compose = load_compose()

    assert set(compose["services"]) == {
        "postgres",
        "object-storage",
        "object-storage-init",
        "batch-worker",
        "orchestrator-web",
        "orchestrator-daemon",
        "model-tracking",
    }
    assert set(compose["networks"]) == {"data", "loopback-access"}
    assert compose["networks"]["data"]["internal"] is True
    loopback = compose["networks"]["loopback-access"]
    assert loopback["driver"] == "bridge"
    assert (
        loopback["driver_opts"]["com.docker.network.bridge.host_binding_ipv4"]
        == "127.0.0.1"
    )
    for service_name in ("batch-worker", "orchestrator-daemon"):
        assert set(compose["services"][service_name]["networks"]) == {"data"}
    for service_name in (
        "postgres",
        "object-storage",
        "object-storage-init",
        "orchestrator-web",
        "model-tracking",
    ):
        assert set(compose["services"][service_name]["networks"]) == {
            "data",
            "loopback-access",
        }
    assert set(compose["volumes"]) == {
        "nunmai-postgres",
        "nunmai-object-storage",
    }


def test_every_published_dependency_port_is_loopback_only() -> None:
    compose = load_compose()
    published = [
        port
        for service in compose["services"].values()
        for port in service.get("ports", [])
    ]

    assert published
    assert all(port.startswith("127.0.0.1:") for port in published)
    assert "127.0.0.1:5432:5432" in published
    assert "127.0.0.1:8333:8333" in published
    assert "127.0.0.1:3001:3000" in published
    assert "127.0.0.1:5000:5000" in published


def test_postgres_bootstraps_separate_non_superuser_owners() -> None:
    compose = load_compose()
    postgres = compose["services"]["postgres"]

    assert postgres["environment"]["POSTGRES_USER"] == "postgres"
    assert any("0000_local_roles.sql" in volume for volume in postgres["volumes"])

    bootstrap = Path("db/bootstrap/0000_local_roles.sql").read_text(encoding="utf-8")
    assert "CREATE ROLE nunmai_app LOGIN" in bootstrap
    assert "GRANT CREATE ON SCHEMA public TO nunmai_app" in bootstrap
    assert "CREATE DATABASE nunmai_dagster OWNER nunmai_dagster" in bootstrap
    assert "CREATE DATABASE nunmai_mlflow OWNER nunmai_mlflow" in bootstrap
    assert "SUPERUSER" not in bootstrap


def test_object_storage_is_authenticated_persistent_and_idempotently_initialized() -> None:
    compose = load_compose()
    storage = compose["services"]["object-storage"]
    initializer = compose["services"]["object-storage-init"]

    assert storage["image"] == "chrislusf/seaweedfs:4.41"
    assert "nunmai-object-storage:/data" in storage["volumes"]
    assert "-ip.bind=0.0.0.0" in storage["command"]
    assert "-s3.ip.bind=0.0.0.0" in storage["command"]
    assert "-s3.config=/etc/seaweedfs/s3.json" in storage["command"]
    assert initializer["depends_on"]["object-storage"]["condition"] == "service_healthy"
    assert isinstance(initializer["command"], list)
    assert len(initializer["command"]) == 1
    initialization_script = initializer["command"][0]
    assert "s3.bucket.list" in initialization_script
    assert "s3.bucket.create -name nunmai-artifacts" in initialization_script
    assert initialization_script.count("timeout 30 weed shell") == 2

    s3_config = json.loads(
        Path("infra/compose/seaweedfs/s3.json").read_text(encoding="utf-8")
    )
    assert len(s3_config["identities"]) == 1
    assert s3_config["identities"][0]["name"] == "nunmai-local"
    assert "Anonymous" not in json.dumps(s3_config)


def test_dagster_uses_postgres_and_loads_only_the_pinned_batch_code_location() -> None:
    compose = load_compose()
    web = compose["services"]["orchestrator-web"]
    daemon = compose["services"]["orchestrator-daemon"]

    assert web["image"] == daemon["image"] == "dagster/dagster-k8s:1.13.15"
    assert web["environment"]["DAGSTER_POSTGRES_HOST"] == "postgres"
    assert web["environment"]["DAGSTER_POSTGRES_DB"] == "nunmai_dagster"
    assert "ports" not in daemon

    dagster_config = yaml.safe_load(
        Path("infra/compose/dagster/dagster.yaml").read_text(encoding="utf-8")
    )
    workspace = yaml.safe_load(
        Path("infra/compose/dagster/workspace.yaml").read_text(encoding="utf-8")
    )
    postgres_db = dagster_config["storage"]["postgres"]["postgres_db"]
    assert postgres_db["password"] == {"env": "DAGSTER_POSTGRES_PASSWORD"}
    assert dagster_config["telemetry"]["enabled"] is False
    assert workspace == {
        "load_from": [
            {
                "grpc_server": {
                    "host": "batch-worker",
                    "port": 4000,
                    "location_name": "nunmai_batch_worker",
                }
            }
        ]
    }
    worker = compose["services"]["batch-worker"]
    assert worker["image"] == "nunmai-batch-worker:local"
    assert worker["build"]["dockerfile"] == "apps/worker/dagster_batch/Dockerfile"
    assert worker["environment"]["NUNMAI_DATABASE_URL"].endswith("@postgres:5432/nunmai")
    assert worker["environment"]["NUNMAI_S3_ENDPOINT_URL"] == "http://object-storage:8333"
    assert worker["environment"]["DAGSTER_POSTGRES_DB"] == "nunmai_dagster"
    assert worker["environment"]["DAGSTER_POSTGRES_USER"] == "nunmai_dagster"
    assert "ports" not in worker
    assert web["depends_on"]["batch-worker"]["condition"] == "service_healthy"
    assert daemon["depends_on"]["batch-worker"]["condition"] == "service_healthy"


def test_mlflow_uses_dedicated_metadata_and_s3_artifact_boundaries() -> None:
    compose = load_compose()
    tracking = compose["services"]["model-tracking"]
    environment = tracking["environment"]

    assert tracking["image"] == "ghcr.io/mlflow/mlflow:v3.15.1-full"
    assert "nunmai_mlflow" in environment["MLFLOW_BACKEND_STORE_URI"]
    assert environment["MLFLOW_ARTIFACTS_DESTINATION"] == "s3://nunmai-artifacts/mlflow"
    assert environment["MLFLOW_S3_ENDPOINT_URL"] == "http://object-storage:8333"
    assert environment["MLFLOW_SERVER_ALLOWED_HOSTS"] != "*"
    assert (
        tracking["depends_on"]["object-storage-init"]["condition"]
        == "service_completed_successfully"
    )


def test_compose_images_match_release_blocked_container_inventory() -> None:
    compose = load_compose()
    inventory = json.loads(
        Path("security/container-images.json").read_text(encoding="utf-8")
    )
    compose_images = {service["image"] for service in compose["services"].values()}
    inventoried_images = {item["image"] for item in inventory["images"]}

    assert compose_images == inventoried_images
    assert inventory["release_eligible"] is False
    assert inventory["release_blockers"]
    assert all(":latest" not in image for image in compose_images)
    assert all(item["digest_required_for_release"] for item in inventory["images"])
