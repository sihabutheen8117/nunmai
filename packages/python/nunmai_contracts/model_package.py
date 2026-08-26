"""Immutable BentoML package and training-serving parity evidence."""

from datetime import datetime
from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from nunmai_contracts.candidate import (
    CandidateEngine,
    CandidateExperimentManifest,
    CandidateRecommendation,
)
from nunmai_contracts.candidate_acceptance import CandidateAcceptanceTransition
from nunmai_contracts.governance import ModelVersionState, contract_fingerprint
from nunmai_contracts.source_snapshot import ID, SHA256


class StrictModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        allow_inf_nan=False,
    )


class ModelPackageState(StrEnum):
    PACKAGE_VALIDATED = "package_validated"


class SignatureInput(StrictModel):
    name: str = Field(min_length=1, max_length=200)
    type: Literal["float64"] = "float64"
    required: Literal[True] = True


class SignatureOutput(StrictModel):
    name: Literal["positive_probability", "predicted_positive"]
    type: Literal["float64", "boolean"]

    @model_validator(mode="after")
    def validate_output_type(self) -> Self:
        expected = (
            "float64" if self.name == "positive_probability" else "boolean"
        )
        if self.type != expected:
            raise ValueError("signature output name and type do not match")
        return self


class BinaryClassificationSignature(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    model_version_id: str = Field(pattern=rf"^mdl_{ID}$")
    engine: Literal[CandidateEngine.AUTOGLUON_TABULAR] = (
        CandidateEngine.AUTOGLUON_TABULAR
    )
    engine_version: str = Field(min_length=1, max_length=80)
    selected_model_name: str = Field(min_length=1, max_length=300)
    inputs: list[SignatureInput] = Field(min_length=1, max_length=2000)
    outputs: list[SignatureOutput] = Field(min_length=2, max_length=2)
    selected_threshold: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def validate_signature(self) -> Self:
        input_names = [item.name for item in self.inputs]
        if len(set(input_names)) != len(input_names):
            raise ValueError("signature input names must be unique")
        output_names = [item.name for item in self.outputs]
        if output_names != ["positive_probability", "predicted_positive"]:
            raise ValueError("signature outputs must use the canonical order")
        return self


class PackageArtifact(StrictModel):
    uri: str = Field(min_length=1, max_length=1000)
    media_type: Literal[
        "application/vnd.bentoml.bento",
        "application/json",
    ]
    byte_size: int = Field(gt=0)
    sha256: str = Field(pattern=SHA256)


class PackagingParityReport(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    probe_partition: Literal["validation"] = "validation"
    row_count: int = Field(gt=0, le=64)
    feature_count: int = Field(gt=0, le=2000)
    probe_inputs_sha256: str = Field(pattern=SHA256)
    source_features_sha256: str = Field(pattern=SHA256)
    packaged_features_sha256: str = Field(pattern=SHA256)
    source_probabilities_sha256: str = Field(pattern=SHA256)
    packaged_probabilities_sha256: str = Field(pattern=SHA256)
    absolute_tolerance: float = Field(ge=0, le=1e-6)
    maximum_absolute_feature_delta: float = Field(ge=0)
    maximum_absolute_probability_delta: float = Field(ge=0)
    predicted_class_mismatch_count: Literal[0] = 0
    model_bytes_match: Literal[True] = True
    signature_match: Literal[True] = True
    transformer_match: Literal[True] = True
    preprocessing_match: Literal[True] = True
    passed: Literal[True] = True

    @model_validator(mode="after")
    def validate_parity(self) -> Self:
        if (
            self.maximum_absolute_feature_delta > self.absolute_tolerance
            or self.maximum_absolute_probability_delta > self.absolute_tolerance
        ):
            raise ValueError("package preprocessing or prediction parity was exceeded")
        return self


class OciImageProvenance(StrictModel):
    image_reference: str = Field(
        min_length=1,
        max_length=500,
        pattern=r"^[a-z0-9][a-z0-9._/-]*(?::[A-Za-z0-9._-]+)?@sha256:[0-9a-f]{64}$",
    )
    image_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    platform: Literal["linux/amd64"] = "linux/amd64"
    builder: Literal["bentoml"] = "bentoml"
    builder_version: str = Field(min_length=1, max_length=80)
    signed: bool = False
    signature_reference: str | None = Field(default=None, min_length=1, max_length=1000)

    @model_validator(mode="after")
    def validate_image(self) -> Self:
        if not self.image_reference.endswith(f"@{self.image_digest}"):
            raise ValueError("image reference must be pinned to image_digest")
        if self.signed != (self.signature_reference is not None):
            raise ValueError("signed image provenance requires a signature reference")
        return self


class ModelPackageManifest(StrictModel):
    """A validated package is immutable evidence, not production authorization."""

    schema_version: Literal["1.0.0"] = "1.0.0"
    deployment_id: str = Field(pattern=rf"^dep_{ID}$")
    packaging_run_id: str = Field(pattern=rf"^run_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    experiment_id: str = Field(pattern=rf"^exp_{ID}$")
    model_version_id: str = Field(pattern=rf"^mdl_{ID}$")
    plan_id: str = Field(pattern=rf"^pln_{ID}$")
    preparation_run_id: str = Field(pattern=rf"^run_{ID}$")
    candidate: CandidateExperimentManifest
    candidate_manifest_sha256: str = Field(pattern=SHA256)
    acceptance_transition: CandidateAcceptanceTransition
    acceptance_transition_sha256: str = Field(pattern=SHA256)
    prepared_manifest_sha256: str = Field(pattern=SHA256)
    transformer_sha256: str = Field(pattern=SHA256)
    source_model_sha256: str = Field(pattern=SHA256)
    source_signature_sha256: str = Field(pattern=SHA256)
    signature: BinaryClassificationSignature
    feature_columns: list[str] = Field(min_length=1, max_length=2000)
    serving_input_columns: list[str] = Field(min_length=1, max_length=2000)
    packager: Literal["bentoml"] = "bentoml"
    packager_version: str = Field(min_length=1, max_length=80)
    bento_tag: str = Field(
        min_length=3,
        max_length=160,
        pattern=r"^[a-z][a-z0-9_-]*:[A-Za-z0-9._-]+$",
    )
    service_source_sha256: str = Field(pattern=SHA256)
    preprocessor_source_sha256: str = Field(pattern=SHA256)
    dependency_lock_sha256: str = Field(pattern=SHA256)
    package_artifact: PackageArtifact
    parity_artifact: PackageArtifact
    parity: PackagingParityReport
    image: OciImageProvenance
    manifest_uri: str = Field(min_length=1, max_length=1000)
    packager_image_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    state: Literal[ModelPackageState.PACKAGE_VALIDATED] = (
        ModelPackageState.PACKAGE_VALIDATED
    )
    production_traffic_authorized: Literal[False] = False
    accepted_at: datetime
    created_at: datetime
    created_by: str = Field(pattern=rf"^svc_{ID}$")

    @model_validator(mode="after")
    def validate_manifest(self) -> Self:
        if self.accepted_at.tzinfo is None or self.created_at.tzinfo is None:
            raise ValueError("package timestamps must be timezone-aware")
        if self.created_at < self.accepted_at:
            raise ValueError("package creation cannot precede candidate acceptance")
        candidate = self.candidate
        transition = self.acceptance_transition
        if (
            candidate.recommendation != CandidateRecommendation.NOMINATE
            or candidate.model_state != ModelVersionState.CANDIDATE
            or transition.to_state != ModelVersionState.ACCEPTED
            or transition.candidate_manifest_sha256
            != contract_fingerprint(candidate)
            or self.candidate_manifest_sha256 != contract_fingerprint(candidate)
            or self.acceptance_transition_sha256 != contract_fingerprint(transition)
        ):
            raise ValueError("package source is not an authoritative accepted candidate")
        if (
            self.organization_id != candidate.organization_id
            or self.project_id != candidate.project_id
            or self.experiment_id != candidate.experiment_id
            or self.model_version_id != candidate.model_version_id
            or self.plan_id != candidate.plan_id
            or self.preparation_run_id != candidate.preparation_run_id
            or transition.organization_id != self.organization_id
            or transition.project_id != self.project_id
            or transition.experiment_id != self.experiment_id
            or transition.model_version_id != self.model_version_id
            or self.prepared_manifest_sha256 != candidate.prepared_manifest_sha256
            or self.source_model_sha256 != candidate.model_artifact.sha256
            or self.source_signature_sha256 != candidate.signature_artifact.sha256
        ):
            raise ValueError("package lineage does not match its accepted candidate")
        if (
            self.signature.model_version_id != self.model_version_id
            or self.signature.engine_version != candidate.engine_version
            or self.signature.selected_model_name != candidate.selected_model_name
            or self.signature.selected_threshold != candidate.selected_threshold
            or [item.name for item in self.signature.inputs] != self.feature_columns
        ):
            raise ValueError("package signature does not match candidate evidence")
        if len(set(self.serving_input_columns)) != len(self.serving_input_columns):
            raise ValueError("serving input columns must be unique")
        prefix = deployment_artifact_prefix(
            self.organization_id,
            self.project_id,
            self.deployment_id,
        )
        if self.manifest_uri != f"{prefix}manifest.json":
            raise ValueError("package manifest URI is not canonical")
        if (
            self.package_artifact.uri != f"{prefix}model.bento"
            or self.package_artifact.media_type != "application/vnd.bentoml.bento"
            or self.parity_artifact.uri != f"{prefix}parity.json"
            or self.parity_artifact.media_type != "application/json"
        ):
            raise ValueError("package artifact URI or media type is not canonical")
        return self


def deployment_artifact_prefix(
    organization_id: str,
    project_id: str,
    deployment_id: str,
) -> str:
    return (
        f"nunmai://tenants/{organization_id}/projects/{project_id}/"
        f"deployments/{deployment_id}/package/"
    )
