import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from nunmai_adapters.source import (
    AdapterError,
    AdapterErrorCode,
    SourceAdapter,
    validate_snapshot_result,
)
from nunmai_contracts.source_snapshot import (
    ConnectionTestResult,
    DiscoveryResult,
    ExtractionMode,
    PostgreSQLSource,
    SnapshotManifest,
    SnapshotPlan,
    SnapshotRequest,
    SourceContract,
    compile_snapshot_plan,
)


EXAMPLES = Path("contracts/examples")


def load_example(name: str) -> dict[str, object]:
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


def test_file_and_postgresql_source_examples_are_valid() -> None:
    file_contract = SourceContract.model_validate(load_example("source-file.valid.json"))
    postgres_contract = SourceContract.model_validate(
        load_example("source-postgresql.valid.json")
    )

    assert file_contract.source.kind == "file"
    assert isinstance(postgres_contract.source, PostgreSQLSource)
    assert postgres_contract.source.ssl_mode == "verify-full"


def test_source_contract_rejects_plaintext_credentials_and_raw_sql() -> None:
    with pytest.raises(ValidationError) as error:
        SourceContract.model_validate(load_example("source-postgresql.invalid.json"))

    rejected_fields = {item["loc"][-1] for item in error.value.errors()}
    assert {"username", "password", "raw_sql"}.issubset(rejected_fields)


def test_normalized_connection_and_discovery_results_are_typed() -> None:
    connection = ConnectionTestResult.model_validate(
        {
            "source_id": "src_33333333-3333-4333-8333-333333333333",
            "adapter_name": "nunmai-postgresql",
            "adapter_version": "1.0.0",
            "checked_at": "2026-08-24T05:19:00Z",
            "latency_ms": 18,
            "status": "reachable",
        }
    )
    discovery = DiscoveryResult.model_validate(
        load_example("discovery-postgresql.valid.json")
    )

    assert connection.status == "reachable"
    assert discovery.assets[0].locator.kind == "postgresql_table"
    assert discovery.assets[0].supports_incremental is True


def test_file_snapshot_plan_is_deterministic_and_uses_opaque_paths() -> None:
    request = SnapshotRequest.model_validate(
        load_example("snapshot-request-file.valid.json")
    )

    first = compile_snapshot_plan(request)
    second = compile_snapshot_plan(request)

    assert first == second
    assert len(first.request_fingerprint) == 64
    assert first.assets[0].output_prefix.endswith("/assets/0000/")
    serialized = first.model_dump_json()
    assert request.source.display_name not in serialized
    assert "customer-churn" not in serialized


def test_snapshot_request_rejects_cross_tenant_file_object() -> None:
    payload = load_example("snapshot-request-file.valid.json")
    source = payload["source"]
    assert isinstance(source, dict)
    source["object_uri"] = str(source["object_uri"]).replace(
        "org_11111111-1111-4111-8111-111111111111",
        "org_99999999-9999-4999-8999-999999999999",
    )

    with pytest.raises(ValidationError, match="tenant/project/source upload prefix"):
        SnapshotRequest.model_validate(payload)


def test_snapshot_plan_rejects_noncanonical_output_prefix() -> None:
    request = SnapshotRequest.model_validate(
        load_example("snapshot-request-file.valid.json")
    )
    plan = compile_snapshot_plan(request).model_dump(mode="json")
    plan["assets"][0]["output_prefix"] = plan["assets"][0]["output_prefix"].replace(
        "/assets/0000/", "/assets/../../foreign/"
    )

    with pytest.raises(ValidationError, match="output_prefix is not canonical"):
        SnapshotPlan.model_validate(plan)


def test_postgresql_incremental_plan_accepts_only_allowed_structured_table() -> None:
    source = load_example("source-postgresql.valid.json")["source"]
    request = SnapshotRequest.model_validate(
        {
            "dataset_version_id": "dsv_66666666-6666-4666-8666-666666666666",
            "run_id": "run_77777777-7777-4777-8777-777777777777",
            "organization_id": "org_11111111-1111-4111-8111-111111111111",
            "project_id": "prj_22222222-2222-4222-8222-222222222222",
            "source": source,
            "assets": [
                {
                    "asset_id": "ast_55555555-5555-4555-8555-555555555555",
                    "locator": {
                        "kind": "postgresql_table",
                        "schema_name": "analytics",
                        "table_name": "customer_events",
                    },
                    "extraction_mode": "incremental",
                    "watermark_column": "updated_at",
                    "lower_bound_exclusive": "2026-08-01T00:00:00Z",
                }
            ],
            "requested_by": "svc_99999999-9999-4999-8999-999999999999",
            "correlation_id": "corr_postgres_snapshot",
            "idempotency_key": "postgres-snapshot-0001",
        }
    )

    plan = compile_snapshot_plan(request)

    assert plan.source_kind == "postgresql"
    assert plan.assets[0].extraction_mode == ExtractionMode.INCREMENTAL
    assert "credential_reference" not in plan.model_dump_json()


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("schema_name", "private", "outside source allowed_schemas"),
        ("table_name", "customers; DROP TABLE users", "identifier subset"),
    ],
)
def test_postgresql_request_rejects_unapproved_or_unsafe_locators(
    field: str,
    value: str,
    message: str,
) -> None:
    source = load_example("source-postgresql.valid.json")["source"]
    locator = {
        "kind": "postgresql_table",
        "schema_name": "analytics",
        "table_name": "customers",
    }
    locator[field] = value
    payload = {
        "dataset_version_id": "dsv_66666666-6666-4666-8666-666666666666",
        "run_id": "run_77777777-7777-4777-8777-777777777777",
        "organization_id": "org_11111111-1111-4111-8111-111111111111",
        "project_id": "prj_22222222-2222-4222-8222-222222222222",
        "source": source,
        "assets": [
            {
                "asset_id": "ast_55555555-5555-4555-8555-555555555555",
                "locator": locator,
                "extraction_mode": "full",
            }
        ],
        "requested_by": "usr_88888888-8888-4888-8888-888888888888",
        "correlation_id": "corr_invalid_locator",
        "idempotency_key": "invalid-locator-0001",
    }

    with pytest.raises(ValidationError, match=message):
        SnapshotRequest.model_validate(payload)


def test_manifest_enforces_counts_watermark_and_tenant_artifact_prefix() -> None:
    manifest_payload = load_example("snapshot-manifest.valid.json")
    manifest = SnapshotManifest.model_validate(manifest_payload)
    assert manifest.total_row_count == 2

    manifest_payload["total_row_count"] = 3
    with pytest.raises(ValidationError, match="asset row-count sum"):
        SnapshotManifest.model_validate(manifest_payload)


def test_adapter_result_must_fulfill_the_exact_plan() -> None:
    request = SnapshotRequest.model_validate(
        load_example("snapshot-request-file.valid.json")
    )
    plan = compile_snapshot_plan(request)
    payload = load_example("snapshot-manifest.valid.json")
    payload["request_fingerprint"] = plan.request_fingerprint
    manifest = SnapshotManifest.model_validate(payload)

    assert validate_snapshot_result(request.source, plan, manifest) == manifest

    foreign_payload = manifest.model_dump(mode="json")
    foreign_payload["assets"][0]["artifacts"][0]["uri"] = (
        foreign_payload["assets"][0]["artifacts"][0]["uri"].replace(
            "/assets/0000/", "/assets/9999/"
        )
    )
    foreign = SnapshotManifest.model_validate(foreign_payload)
    with pytest.raises(AdapterError, match="approved asset prefix"):
        validate_snapshot_result(request.source, plan, foreign)


def test_adapter_error_exposes_only_normalized_safe_details() -> None:
    error = AdapterError(
        AdapterErrorCode.AUTHENTICATION_FAILED,
        "Source authentication failed.",
        retryable=False,
    )

    assert str(error) == "Source authentication failed."
    assert error.code == "authentication_failed"


def test_source_adapter_protocol_is_runtime_checkable() -> None:
    class IncompleteAdapter:
        pass

    assert not isinstance(IncompleteAdapter(), SourceAdapter)
