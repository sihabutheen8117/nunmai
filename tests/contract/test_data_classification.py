from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from nunmai_contracts.data_classification import (
    DataClassificationManifest,
    DataHandlingRequest,
    HandlingOutcome,
    ProtectionControl,
    evaluate_data_handling,
)


EXAMPLES = Path("contracts/examples")
NOW = datetime(2026, 8, 24, 11, 0, tzinfo=timezone.utc)


def load(name: str) -> dict[str, object]:
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


def manifest() -> DataClassificationManifest:
    return DataClassificationManifest.model_validate(
        load("data-classification.valid.json")
    )


def request() -> DataHandlingRequest:
    return DataHandlingRequest.model_validate(load("data-handling-request.valid.json"))


def test_valid_classification_and_handling_examples_allow_safe_preparation() -> None:
    decision = evaluate_data_handling(manifest(), request(), NOW)

    assert decision.outcome == HandlingOutcome.ALLOW
    assert decision.effective_sensitivity == "confidential"
    assert decision.missing_controls == []
    assert decision.reasons == ["policy_satisfied"]


def test_manifest_rejects_category_underclassification() -> None:
    payload = load("data-classification.valid.json")
    payload["fields"][0]["sensitivity"] = "internal"

    with pytest.raises(ValidationError, match="below its category minimum"):
        DataClassificationManifest.model_validate(payload)


def test_manifest_derives_overall_level_and_personal_data_flag() -> None:
    payload = load("data-classification.valid.json")
    payload["overall_sensitivity"] = "internal"
    with pytest.raises(ValidationError, match="highest field level"):
        DataClassificationManifest.model_validate(payload)

    payload = load("data-classification.valid.json")
    payload["contains_personal_data"] = False
    with pytest.raises(ValidationError, match="derived from field categories"):
        DataClassificationManifest.model_validate(payload)


def test_ambiguous_or_low_confidence_fields_cannot_silently_skip_review() -> None:
    payload = load("data-classification.valid.json")
    payload["fields"][1].update(
        {
            "categories": ["unknown"],
            "sensitivity": "confidential",
            "confidence": 0.7,
            "review_status": "not_required",
        }
    )

    with pytest.raises(ValidationError, match="require review"):
        DataClassificationManifest.model_validate(payload)


def test_unclassified_requested_field_fails_closed() -> None:
    payload = load("data-handling-request.valid.json")
    payload["fields"][0]["column_name"] = "not_in_manifest"
    decision = evaluate_data_handling(
        manifest(), DataHandlingRequest.model_validate(payload), NOW
    )

    assert decision.outcome == HandlingOutcome.DENY
    assert decision.reasons == ["field_not_classified"]


def test_direct_identifier_cannot_be_used_as_model_feature() -> None:
    payload = load("data-handling-request.valid.json")
    payload.update(
        {
            "operation": "train",
            "destination": "isolated_execution",
            "payload_form": "row_values",
        }
    )
    payload["fields"][0]["intended_use"] = "model_feature"
    decision = evaluate_data_handling(
        manifest(), DataHandlingRequest.model_validate(payload), NOW
    )

    assert decision.outcome == HandlingOutcome.DENY
    assert "identifier_as_feature_prohibited" in decision.reasons


def test_credential_values_cannot_leave_ingestion_or_profiling() -> None:
    classification = load("data-classification.valid.json")
    classification["fields"][0].update(
        {
            "categories": ["credential"],
            "sensitivity": "restricted",
        }
    )
    classification["overall_sensitivity"] = "restricted"
    handling = load("data-handling-request.valid.json")
    handling.update({"operation": "train", "payload_form": "row_values"})
    decision = evaluate_data_handling(
        DataClassificationManifest.model_validate(classification),
        DataHandlingRequest.model_validate(handling),
        NOW,
    )

    assert decision.outcome == HandlingOutcome.DENY
    assert "credential_use_prohibited" in decision.reasons


def test_row_values_cannot_enter_telemetry_or_model_tracking() -> None:
    for operation, destination in (
        ("telemetry", "tenant_telemetry"),
        ("model_tracking", "model_artifact"),
    ):
        payload = load("data-handling-request.valid.json")
        payload.update(
            {
                "operation": operation,
                "destination": destination,
                "payload_form": "row_values",
            }
        )
        decision = evaluate_data_handling(
            manifest(), DataHandlingRequest.model_validate(payload), NOW
        )
        assert decision.outcome == HandlingOutcome.DENY
        assert "row_values_prohibited" in decision.reasons


def test_external_llm_allows_only_sanitized_non_confidential_schema_metadata() -> None:
    payload = load("data-handling-request.valid.json")
    payload.update(
        {
            "operation": "external_llm",
            "destination": "approved_third_party",
            "payload_form": "schema_metadata",
        }
    )
    confidential = evaluate_data_handling(
        manifest(), DataHandlingRequest.model_validate(payload), NOW
    )
    assert confidential.outcome == HandlingOutcome.DENY
    assert "third_party_data_prohibited" in confidential.reasons

    public_manifest = load("data-classification.valid.json")
    public_manifest["fields"] = [
        {
            "asset_id": "ast_55555555-5555-4555-8555-555555555555",
            "column_name": "public_indicator",
            "categories": ["public_information"],
            "sensitivity": "public",
            "confidence": 1.0,
            "detection_sources": ["source_declaration"],
            "review_status": "not_required",
        }
    ]
    public_manifest["overall_sensitivity"] = "public"
    public_manifest["contains_personal_data"] = False
    payload["fields"] = [
        {
            "asset_id": "ast_55555555-5555-4555-8555-555555555555",
            "column_name": "public_indicator",
            "intended_use": "quality_signal",
        }
    ]
    payload["declared_controls"] = ["redaction", "purpose_binding"]
    allowed = evaluate_data_handling(
        DataClassificationManifest.model_validate(public_manifest),
        DataHandlingRequest.model_validate(payload),
        NOW,
    )
    assert allowed.outcome == HandlingOutcome.ALLOW


def test_restricted_training_requires_current_scoped_data_use_authorization() -> None:
    classification = load("data-classification.valid.json")
    classification["fields"][1].update(
        {"categories": ["financial"], "sensitivity": "restricted"}
    )
    classification["overall_sensitivity"] = "restricted"
    handling = load("data-handling-request.valid.json")
    handling.update({"operation": "train", "payload_form": "row_values"})
    handling["fields"] = [handling["fields"][1]]
    handling["declared_controls"] = [
        "tenant_scope",
        "access_logging",
        "purpose_binding",
        "encryption_at_rest",
        "encryption_in_transit",
        "retention_bound",
        "workload_identity",
    ]

    without_approval = evaluate_data_handling(
        DataClassificationManifest.model_validate(classification),
        DataHandlingRequest.model_validate(handling),
        NOW,
    )
    assert without_approval.outcome == HandlingOutcome.REQUIRE_HUMAN_APPROVAL
    assert "data_use_approval_required" in without_approval.reasons

    handling["authorization"] = {
        "approval_id": "apr_14141414-1414-4414-8414-141414141414",
        "dataset_version_id": handling["dataset_version_id"],
        "allowed_operations": ["train"],
        "approval_evaluation_sha256": "b" * 64,
        "valid_until": (NOW + timedelta(days=1)).isoformat(),
    }
    approved = evaluate_data_handling(
        DataClassificationManifest.model_validate(classification),
        DataHandlingRequest.model_validate(handling),
        NOW,
    )
    assert approved.outcome == HandlingOutcome.ALLOW


def test_missing_controls_are_returned_as_machine_actionable_requirements() -> None:
    payload = load("data-handling-request.valid.json")
    payload["declared_controls"] = []
    decision = evaluate_data_handling(
        manifest(), DataHandlingRequest.model_validate(payload), NOW
    )

    assert decision.outcome == HandlingOutcome.REQUIRE_CONTROLS
    assert ProtectionControl.TOKENIZATION in decision.missing_controls
    assert ProtectionControl.ENCRYPTION_AT_REST in decision.missing_controls


def test_handling_decision_is_deterministic_for_fixed_inputs_and_time() -> None:
    first = evaluate_data_handling(manifest(), request(), NOW)
    second = evaluate_data_handling(manifest(), request(), NOW)

    assert first.model_dump(mode="json") == second.model_dump(mode="json")


def test_contracts_reject_unknown_fields_and_plaintext_secret_properties() -> None:
    payload = load("data-handling-request.valid.json")
    payload["password"] = "must-not-be-accepted"
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        DataHandlingRequest.model_validate(payload)

    forbidden = {"password", "token", "client_secret", "connection_string"}

    def keys(value: object) -> set[str]:
        if isinstance(value, dict):
            return set(value).union(*(keys(item) for item in value.values()))
        if isinstance(value, list):
            return set().union(*(keys(item) for item in value))
        return set()

    assert not forbidden.intersection(keys(load("data-classification.valid.json")))
    assert not forbidden.intersection(keys(load("data-handling-request.valid.json")))
