"""Version 1 data-classification and deterministic handling-policy contracts."""

from datetime import datetime
from enum import StrEnum
import hashlib
import json
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

ID = r"[0-9a-f-]{36}"
SHA256 = r"^[0-9a-f]{64}$"


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SensitivityLevel(StrEnum):
    PUBLIC = "public"
    INTERNAL = "internal"
    CONFIDENTIAL = "confidential"
    RESTRICTED = "restricted"


SENSITIVITY_RANK = {
    SensitivityLevel.PUBLIC: 0,
    SensitivityLevel.INTERNAL: 1,
    SensitivityLevel.CONFIDENTIAL: 2,
    SensitivityLevel.RESTRICTED: 3,
}


class DataCategory(StrEnum):
    PUBLIC_INFORMATION = "public_information"
    OPERATIONAL = "operational"
    BUSINESS_CONFIDENTIAL = "business_confidential"
    DIRECT_IDENTIFIER = "direct_identifier"
    QUASI_IDENTIFIER = "quasi_identifier"
    CONTACT = "contact"
    PRECISE_LOCATION = "precise_location"
    DEMOGRAPHIC = "demographic"
    FINANCIAL = "financial"
    HEALTH = "health"
    BIOMETRIC = "biometric"
    CREDENTIAL = "credential"
    AUTHENTICATION = "authentication"
    DEVICE_NETWORK = "device_network"
    FREE_TEXT = "free_text"
    TARGET_LABEL = "target_label"
    PREDICTION = "prediction"
    UNKNOWN = "unknown"


CATEGORY_MINIMUM_LEVEL = {
    DataCategory.PUBLIC_INFORMATION: SensitivityLevel.PUBLIC,
    DataCategory.OPERATIONAL: SensitivityLevel.INTERNAL,
    DataCategory.TARGET_LABEL: SensitivityLevel.INTERNAL,
    DataCategory.BUSINESS_CONFIDENTIAL: SensitivityLevel.CONFIDENTIAL,
    DataCategory.DIRECT_IDENTIFIER: SensitivityLevel.CONFIDENTIAL,
    DataCategory.QUASI_IDENTIFIER: SensitivityLevel.CONFIDENTIAL,
    DataCategory.CONTACT: SensitivityLevel.CONFIDENTIAL,
    DataCategory.DEMOGRAPHIC: SensitivityLevel.CONFIDENTIAL,
    DataCategory.DEVICE_NETWORK: SensitivityLevel.CONFIDENTIAL,
    DataCategory.FREE_TEXT: SensitivityLevel.CONFIDENTIAL,
    DataCategory.PREDICTION: SensitivityLevel.CONFIDENTIAL,
    DataCategory.UNKNOWN: SensitivityLevel.CONFIDENTIAL,
    DataCategory.PRECISE_LOCATION: SensitivityLevel.RESTRICTED,
    DataCategory.FINANCIAL: SensitivityLevel.RESTRICTED,
    DataCategory.HEALTH: SensitivityLevel.RESTRICTED,
    DataCategory.BIOMETRIC: SensitivityLevel.RESTRICTED,
    DataCategory.CREDENTIAL: SensitivityLevel.RESTRICTED,
    DataCategory.AUTHENTICATION: SensitivityLevel.RESTRICTED,
}

PERSONAL_CATEGORIES = {
    DataCategory.DIRECT_IDENTIFIER,
    DataCategory.QUASI_IDENTIFIER,
    DataCategory.CONTACT,
    DataCategory.PRECISE_LOCATION,
    DataCategory.DEMOGRAPHIC,
    DataCategory.FINANCIAL,
    DataCategory.HEALTH,
    DataCategory.BIOMETRIC,
    DataCategory.CREDENTIAL,
    DataCategory.AUTHENTICATION,
    DataCategory.DEVICE_NETWORK,
}

AMBIGUOUS_CATEGORIES = {DataCategory.FREE_TEXT, DataCategory.UNKNOWN}


class DetectionSource(StrEnum):
    SOURCE_DECLARATION = "source_declaration"
    NAME_RULE = "name_rule"
    VALUE_PATTERN = "value_pattern"
    STATISTICAL_PROFILE = "statistical_profile"
    HUMAN_CONFIRMATION = "human_confirmation"


class ReviewStatus(StrEnum):
    NOT_REQUIRED = "not_required"
    REQUIRED = "required"
    CONFIRMED = "confirmed"


class FieldClassification(StrictModel):
    asset_id: str = Field(pattern=rf"^ast_{ID}$")
    column_name: str = Field(min_length=1, max_length=200)
    categories: list[DataCategory] = Field(min_length=1, max_length=12)
    sensitivity: SensitivityLevel
    confidence: float = Field(ge=0, le=1)
    detection_sources: list[DetectionSource] = Field(min_length=1, max_length=5)
    review_status: ReviewStatus

    @model_validator(mode="after")
    def validate_classification(self) -> Self:
        if len(set(self.categories)) != len(self.categories):
            raise ValueError("field categories must be unique")
        if len(set(self.detection_sources)) != len(self.detection_sources):
            raise ValueError("detection sources must be unique")
        if any(ord(character) < 32 for character in self.column_name):
            raise ValueError("column_name cannot contain control characters")
        minimum = max(
            (CATEGORY_MINIMUM_LEVEL[category] for category in self.categories),
            key=lambda level: SENSITIVITY_RANK[level],
        )
        if SENSITIVITY_RANK[self.sensitivity] < SENSITIVITY_RANK[minimum]:
            raise ValueError("field sensitivity is below its category minimum")
        if self.sensitivity == SensitivityLevel.PUBLIC and set(self.categories) != {
            DataCategory.PUBLIC_INFORMATION
        }:
            raise ValueError("public fields may contain only public_information")
        ambiguous = bool(set(self.categories).intersection(AMBIGUOUS_CATEGORIES))
        needs_review = ambiguous or self.confidence < 0.9
        if needs_review and self.review_status == ReviewStatus.NOT_REQUIRED:
            raise ValueError("ambiguous or low-confidence fields require review")
        if self.review_status == ReviewStatus.CONFIRMED:
            if DetectionSource.HUMAN_CONFIRMATION not in self.detection_sources:
                raise ValueError("confirmed fields require human_confirmation evidence")
        elif DetectionSource.HUMAN_CONFIRMATION in self.detection_sources:
            raise ValueError("human_confirmation evidence requires confirmed status")
        return self


class DataClassificationManifest(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    classification_id: str = Field(pattern=rf"^cls_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    dataset_version_id: str = Field(pattern=rf"^dsv_{ID}$")
    snapshot_manifest_sha256: str = Field(pattern=SHA256)
    policy_version: Literal["data-handling-v1"] = "data-handling-v1"
    created_at: datetime
    created_by: str = Field(pattern=rf"^(usr|svc)_{ID}$")
    overall_sensitivity: SensitivityLevel
    contains_personal_data: bool
    fields: list[FieldClassification] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_manifest(self) -> Self:
        if self.created_at.tzinfo is None:
            raise ValueError("created_at must be timezone-aware")
        keys = [(field.asset_id, field.column_name.casefold()) for field in self.fields]
        if len(set(keys)) != len(keys):
            raise ValueError("classified fields must be unique within an asset")
        derived_level = max(
            (field.sensitivity for field in self.fields),
            key=lambda level: SENSITIVITY_RANK[level],
        )
        if self.overall_sensitivity != derived_level:
            raise ValueError("overall_sensitivity must equal the highest field level")
        derived_personal = any(
            set(field.categories).intersection(PERSONAL_CATEGORIES)
            for field in self.fields
        )
        if self.contains_personal_data != derived_personal:
            raise ValueError("contains_personal_data must be derived from field categories")
        return self


class HandlingOperation(StrEnum):
    INGEST = "ingest"
    PROFILE = "profile"
    PREPARE = "prepare"
    TRAIN = "train"
    BATCH_INFERENCE = "batch_inference"
    ONLINE_INFERENCE = "online_inference"
    MODEL_TRACKING = "model_tracking"
    TELEMETRY = "telemetry"
    CUSTOMER_EXPORT = "customer_export"
    SUPPORT_ACCESS = "support_access"
    EXTERNAL_LLM = "external_llm"


class HandlingDestination(StrEnum):
    TENANT_RAW = "tenant_raw"
    TENANT_DERIVED = "tenant_derived"
    ISOLATED_EXECUTION = "isolated_execution"
    MODEL_ARTIFACT = "model_artifact"
    SERVING_RUNTIME = "serving_runtime"
    TENANT_TELEMETRY = "tenant_telemetry"
    CUSTOMER_DESTINATION = "customer_destination"
    OPERATOR_WORKSTATION = "operator_workstation"
    APPROVED_THIRD_PARTY = "approved_third_party"


ALLOWED_DESTINATIONS = {
    HandlingOperation.INGEST: {HandlingDestination.TENANT_RAW},
    HandlingOperation.PROFILE: {
        HandlingDestination.TENANT_DERIVED,
        HandlingDestination.ISOLATED_EXECUTION,
    },
    HandlingOperation.PREPARE: {
        HandlingDestination.TENANT_DERIVED,
        HandlingDestination.ISOLATED_EXECUTION,
    },
    HandlingOperation.TRAIN: {HandlingDestination.ISOLATED_EXECUTION},
    HandlingOperation.BATCH_INFERENCE: {HandlingDestination.ISOLATED_EXECUTION},
    HandlingOperation.ONLINE_INFERENCE: {HandlingDestination.SERVING_RUNTIME},
    HandlingOperation.MODEL_TRACKING: {HandlingDestination.MODEL_ARTIFACT},
    HandlingOperation.TELEMETRY: {HandlingDestination.TENANT_TELEMETRY},
    HandlingOperation.CUSTOMER_EXPORT: {HandlingDestination.CUSTOMER_DESTINATION},
    HandlingOperation.SUPPORT_ACCESS: {HandlingDestination.OPERATOR_WORKSTATION},
    HandlingOperation.EXTERNAL_LLM: {HandlingDestination.APPROVED_THIRD_PARTY},
}


class PayloadForm(StrEnum):
    ROW_VALUES = "row_values"
    TOKENIZED_VALUES = "tokenized_values"
    AGGREGATE_STATISTICS = "aggregate_statistics"
    SCHEMA_METADATA = "schema_metadata"


class FieldUseKind(StrEnum):
    MODEL_FEATURE = "model_feature"
    TARGET = "target"
    ENTITY_KEY = "entity_key"
    JOIN_KEY = "join_key"
    QUALITY_SIGNAL = "quality_signal"
    MONITORING_SIGNAL = "monitoring_signal"


class FieldUse(StrictModel):
    asset_id: str = Field(pattern=rf"^ast_{ID}$")
    column_name: str = Field(min_length=1, max_length=200)
    intended_use: FieldUseKind


class ProtectionControl(StrEnum):
    TENANT_SCOPE = "tenant_scope"
    ACCESS_LOGGING = "access_logging"
    ENCRYPTION_AT_REST = "encryption_at_rest"
    ENCRYPTION_IN_TRANSIT = "encryption_in_transit"
    RETENTION_BOUND = "retention_bound"
    WORKLOAD_IDENTITY = "workload_identity"
    TOKENIZATION = "tokenization"
    COLUMN_MASKING = "column_masking"
    REDACTION = "redaction"
    AGGREGATION_ONLY = "aggregation_only"
    PURPOSE_BINDING = "purpose_binding"


class DataUseAuthorization(StrictModel):
    approval_id: str = Field(pattern=rf"^apr_{ID}$")
    dataset_version_id: str = Field(pattern=rf"^dsv_{ID}$")
    allowed_operations: list[HandlingOperation] = Field(min_length=1, max_length=11)
    approval_evaluation_sha256: str = Field(pattern=SHA256)
    valid_until: datetime

    @model_validator(mode="after")
    def validate_authorization(self) -> Self:
        if self.valid_until.tzinfo is None:
            raise ValueError("authorization valid_until must be timezone-aware")
        if len(set(self.allowed_operations)) != len(self.allowed_operations):
            raise ValueError("authorization operations must be unique")
        return self


class DataHandlingRequest(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    request_id: str = Field(pattern=rf"^dhq_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    dataset_version_id: str = Field(pattern=rf"^dsv_{ID}$")
    requested_by: str = Field(pattern=rf"^(usr|svc)_{ID}$")
    requested_at: datetime
    purpose: str = Field(min_length=10, max_length=500)
    operation: HandlingOperation
    destination: HandlingDestination
    payload_form: PayloadForm
    fields: list[FieldUse] = Field(min_length=1)
    declared_controls: list[ProtectionControl] = Field(default_factory=list)
    authorization: DataUseAuthorization | None = None

    @model_validator(mode="after")
    def validate_request(self) -> Self:
        if self.requested_at.tzinfo is None:
            raise ValueError("requested_at must be timezone-aware")
        field_keys = [(field.asset_id, field.column_name.casefold()) for field in self.fields]
        if len(set(field_keys)) != len(field_keys):
            raise ValueError("request fields must be unique")
        if len(set(self.declared_controls)) != len(self.declared_controls):
            raise ValueError("declared controls must be unique")
        return self


class HandlingOutcome(StrEnum):
    ALLOW = "allow"
    REQUIRE_CONTROLS = "require_controls"
    REQUIRE_HUMAN_APPROVAL = "require_human_approval"
    DENY = "deny"


class HandlingReason(StrEnum):
    DESTINATION_NOT_ALLOWED = "destination_not_allowed"
    FIELD_NOT_CLASSIFIED = "field_not_classified"
    CLASSIFICATION_REVIEW_REQUIRED = "classification_review_required"
    CREDENTIAL_USE_PROHIBITED = "credential_use_prohibited"
    IDENTIFIER_AS_FEATURE_PROHIBITED = "identifier_as_feature_prohibited"
    TARGET_USE_MISMATCH = "target_use_mismatch"
    ROW_VALUES_PROHIBITED = "row_values_prohibited"
    THIRD_PARTY_DATA_PROHIBITED = "third_party_data_prohibited"
    SUPPORT_VALUES_MUST_BE_PROTECTED = "support_values_must_be_protected"
    DATA_USE_APPROVAL_REQUIRED = "data_use_approval_required"
    DATA_USE_AUTHORIZATION_INVALID = "data_use_authorization_invalid"
    REQUIRED_CONTROLS_MISSING = "required_controls_missing"
    POLICY_SATISFIED = "policy_satisfied"


class DataHandlingDecision(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    request_id: str = Field(pattern=rf"^dhq_{ID}$")
    request_fingerprint: str = Field(pattern=SHA256)
    policy_version: Literal["data-handling-v1"] = "data-handling-v1"
    evaluated_at: datetime
    outcome: HandlingOutcome
    effective_sensitivity: SensitivityLevel
    required_controls: list[ProtectionControl]
    missing_controls: list[ProtectionControl]
    reasons: list[HandlingReason] = Field(min_length=1)


def _fingerprint(model: BaseModel) -> str:
    encoded = json.dumps(
        model.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _required_controls(level: SensitivityLevel) -> set[ProtectionControl]:
    if level == SensitivityLevel.PUBLIC:
        return set()
    controls = {
        ProtectionControl.TENANT_SCOPE,
        ProtectionControl.ACCESS_LOGGING,
        ProtectionControl.PURPOSE_BINDING,
    }
    if SENSITIVITY_RANK[level] >= SENSITIVITY_RANK[SensitivityLevel.CONFIDENTIAL]:
        controls.update(
            {
                ProtectionControl.ENCRYPTION_AT_REST,
                ProtectionControl.ENCRYPTION_IN_TRANSIT,
                ProtectionControl.RETENTION_BOUND,
                ProtectionControl.WORKLOAD_IDENTITY,
            }
        )
    return controls


def evaluate_data_handling(
    manifest: DataClassificationManifest,
    request: DataHandlingRequest,
    evaluated_at: datetime,
) -> DataHandlingDecision:
    """Evaluate a requested data movement/use against the fixed Phase 0 policy."""

    if evaluated_at.tzinfo is None:
        raise ValueError("evaluated_at must be timezone-aware")
    if (
        manifest.organization_id != request.organization_id
        or manifest.project_id != request.project_id
        or manifest.dataset_version_id != request.dataset_version_id
    ):
        raise ValueError("classification manifest and request scope must match")

    field_index = {
        (field.asset_id, field.column_name.casefold()): field
        for field in manifest.fields
    }
    selected: list[tuple[FieldUse, FieldClassification]] = []
    for use in request.fields:
        classified = field_index.get((use.asset_id, use.column_name.casefold()))
        if classified is None:
            return _decision(
                request,
                evaluated_at,
                manifest.overall_sensitivity,
                set(),
                HandlingOutcome.DENY,
                {HandlingReason.FIELD_NOT_CLASSIFIED},
            )
        selected.append((use, classified))

    effective = max(
        (field.sensitivity for _, field in selected),
        key=lambda level: SENSITIVITY_RANK[level],
    )
    controls = _required_controls(effective)
    reasons: set[HandlingReason] = set()
    deny = False
    approval_required = False

    if request.destination not in ALLOWED_DESTINATIONS[request.operation]:
        deny = True
        reasons.add(HandlingReason.DESTINATION_NOT_ALLOWED)

    for use, field in selected:
        categories = set(field.categories)
        if field.review_status == ReviewStatus.REQUIRED:
            approval_required = True
            reasons.add(HandlingReason.CLASSIFICATION_REVIEW_REQUIRED)
        if categories.intersection({DataCategory.CREDENTIAL, DataCategory.AUTHENTICATION}):
            if request.operation not in {HandlingOperation.INGEST, HandlingOperation.PROFILE}:
                deny = True
                reasons.add(HandlingReason.CREDENTIAL_USE_PROHIBITED)
        if use.intended_use == FieldUseKind.MODEL_FEATURE and categories.intersection(
            {
                DataCategory.DIRECT_IDENTIFIER,
                DataCategory.CONTACT,
                DataCategory.CREDENTIAL,
                DataCategory.AUTHENTICATION,
                DataCategory.BIOMETRIC,
            }
        ):
            deny = True
            reasons.add(HandlingReason.IDENTIFIER_AS_FEATURE_PROHIBITED)
        if DataCategory.TARGET_LABEL in categories and use.intended_use != FieldUseKind.TARGET:
            deny = True
            reasons.add(HandlingReason.TARGET_USE_MISMATCH)
        if use.intended_use in {FieldUseKind.ENTITY_KEY, FieldUseKind.JOIN_KEY} and categories.intersection(
            {DataCategory.DIRECT_IDENTIFIER, DataCategory.CONTACT}
        ):
            controls.add(ProtectionControl.TOKENIZATION)

    if request.payload_form == PayloadForm.TOKENIZED_VALUES:
        controls.add(ProtectionControl.TOKENIZATION)
    if request.payload_form == PayloadForm.AGGREGATE_STATISTICS:
        controls.add(ProtectionControl.AGGREGATION_ONLY)

    if request.operation in {HandlingOperation.TELEMETRY, HandlingOperation.MODEL_TRACKING}:
        if request.payload_form not in {
            PayloadForm.AGGREGATE_STATISTICS,
            PayloadForm.SCHEMA_METADATA,
        }:
            deny = True
            reasons.add(HandlingReason.ROW_VALUES_PROHIBITED)
        controls.add(ProtectionControl.REDACTION)

    if request.operation == HandlingOperation.EXTERNAL_LLM:
        controls.update({ProtectionControl.REDACTION, ProtectionControl.PURPOSE_BINDING})
        if (
            request.payload_form != PayloadForm.SCHEMA_METADATA
            or SENSITIVITY_RANK[effective]
            >= SENSITIVITY_RANK[SensitivityLevel.CONFIDENTIAL]
        ):
            deny = True
            reasons.add(HandlingReason.THIRD_PARTY_DATA_PROHIBITED)

    if request.operation == HandlingOperation.SUPPORT_ACCESS:
        if request.payload_form not in {
            PayloadForm.TOKENIZED_VALUES,
            PayloadForm.AGGREGATE_STATISTICS,
            PayloadForm.SCHEMA_METADATA,
        }:
            deny = True
            reasons.add(HandlingReason.SUPPORT_VALUES_MUST_BE_PROTECTED)
        controls.add(ProtectionControl.COLUMN_MASKING)

    sensitive_approval_operations = {
        HandlingOperation.TRAIN,
        HandlingOperation.BATCH_INFERENCE,
        HandlingOperation.ONLINE_INFERENCE,
        HandlingOperation.CUSTOMER_EXPORT,
        HandlingOperation.SUPPORT_ACCESS,
    }
    if (
        SENSITIVITY_RANK[effective] >= SENSITIVITY_RANK[SensitivityLevel.RESTRICTED]
        and request.operation in sensitive_approval_operations
    ) or (
        SENSITIVITY_RANK[effective] >= SENSITIVITY_RANK[SensitivityLevel.CONFIDENTIAL]
        and request.operation == HandlingOperation.CUSTOMER_EXPORT
    ):
        authorization = request.authorization
        if authorization is None:
            approval_required = True
            reasons.add(HandlingReason.DATA_USE_APPROVAL_REQUIRED)
        elif (
            authorization.dataset_version_id != request.dataset_version_id
            or request.operation not in authorization.allowed_operations
            or authorization.valid_until <= evaluated_at
        ):
            approval_required = True
            reasons.add(HandlingReason.DATA_USE_AUTHORIZATION_INVALID)

    missing = controls.difference(request.declared_controls)
    if deny:
        outcome = HandlingOutcome.DENY
    elif approval_required:
        outcome = HandlingOutcome.REQUIRE_HUMAN_APPROVAL
    elif missing:
        outcome = HandlingOutcome.REQUIRE_CONTROLS
        reasons.add(HandlingReason.REQUIRED_CONTROLS_MISSING)
    else:
        outcome = HandlingOutcome.ALLOW
        reasons.add(HandlingReason.POLICY_SATISFIED)

    return _decision(request, evaluated_at, effective, controls, outcome, reasons, missing)


def _decision(
    request: DataHandlingRequest,
    evaluated_at: datetime,
    effective: SensitivityLevel,
    controls: set[ProtectionControl],
    outcome: HandlingOutcome,
    reasons: set[HandlingReason],
    missing: set[ProtectionControl] | None = None,
) -> DataHandlingDecision:
    return DataHandlingDecision(
        request_id=request.request_id,
        request_fingerprint=_fingerprint(request),
        evaluated_at=evaluated_at,
        outcome=outcome,
        effective_sensitivity=effective,
        required_controls=sorted(controls, key=str),
        missing_controls=sorted(missing or set(), key=str),
        reasons=sorted(reasons, key=str),
    )
