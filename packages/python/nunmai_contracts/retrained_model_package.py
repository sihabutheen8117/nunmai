"""Immutable package evidence for an accepted retrained challenger."""

from datetime import datetime
import hashlib
import json
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from nunmai_contracts.governance import ModelVersionState, contract_fingerprint
from nunmai_contracts.model_package import (
    BinaryClassificationSignature,
    ModelPackageManifest,
    ModelPackageState,
    OciImageProvenance,
    PackageArtifact,
    PackagingParityReport,
    deployment_artifact_prefix,
)
from nunmai_contracts.retraining_acceptance import (
    RetrainedCandidateAcceptanceTransition,
    RetrainedChallengerCandidate,
)
from nunmai_contracts.retraining_execution import (
    RetrainingComparisonArtifact,
    RetrainingComparisonOutcome,
)
from nunmai_contracts.source_snapshot import ID, SHA256


class StrictModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        allow_inf_nan=False,
    )


def _signature_sha256(signature: BinaryClassificationSignature) -> str:
    content = (
        json.dumps(
            signature.model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")
    return hashlib.sha256(content).hexdigest()


class RetrainedModelPackageManifest(StrictModel):
    """Validated deployment artifact without champion or traffic authority."""

    schema_version: Literal["1.0.0"] = "1.0.0"
    deployment_id: str = Field(pattern=rf"^dep_{ID}$")
    packaging_run_id: str = Field(pattern=rf"^run_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    candidate_id: str = Field(pattern=rf"^rcc_{ID}$")
    comparison_id: str = Field(pattern=rf"^rtc_{ID}$")
    challenger_id: str = Field(pattern=rf"^chl_{ID}$")
    proposal_id: str = Field(pattern=rf"^rtp_{ID}$")
    model_version_id: str = Field(pattern=rf"^mdl_{ID}$")
    plan_id: str = Field(pattern=rf"^pln_{ID}$")
    preparation_run_id: str = Field(pattern=rf"^run_{ID}$")
    candidate: RetrainedChallengerCandidate
    candidate_manifest_sha256: str = Field(pattern=SHA256)
    acceptance_transition: RetrainedCandidateAcceptanceTransition
    acceptance_transition_sha256: str = Field(pattern=SHA256)
    incumbent_package: ModelPackageManifest
    incumbent_package_sha256: str = Field(pattern=SHA256)
    prepared_manifest_sha256: str = Field(pattern=SHA256)
    transformer_sha256: str = Field(pattern=SHA256)
    source_model_sha256: str = Field(pattern=SHA256)
    source_model_clone: RetrainingComparisonArtifact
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
    promotion_authorized: Literal[False] = False
    champion_alias_changed: Literal[False] = False
    production_traffic_authorized: Literal[False] = False
    accepted_at: datetime
    created_at: datetime
    created_by: str = Field(pattern=rf"^svc_{ID}$")

    @model_validator(mode="after")
    def validate_manifest(self) -> Self:
        if self.accepted_at.tzinfo is None or self.created_at.tzinfo is None:
            raise ValueError("retrained package timestamps must be timezone-aware")
        if self.created_at < self.accepted_at:
            raise ValueError("package creation cannot precede candidate acceptance")
        candidate = self.candidate
        comparison = candidate.comparison
        transition = self.acceptance_transition
        incumbent = self.incumbent_package
        if (
            comparison.outcome != RetrainingComparisonOutcome.COMPARISON_PASSED
            or candidate.model_state != ModelVersionState.CANDIDATE
            or transition.to_state != ModelVersionState.ACCEPTED
            or transition.candidate_manifest_sha256 != contract_fingerprint(candidate)
            or self.candidate_manifest_sha256 != contract_fingerprint(candidate)
            or self.acceptance_transition_sha256 != contract_fingerprint(transition)
            or self.accepted_at != transition.transitioned_at
        ):
            raise ValueError("package source is not an accepted retrained challenger")
        if (
            self.organization_id != candidate.organization_id
            or self.project_id != candidate.project_id
            or self.candidate_id != candidate.candidate_id
            or self.comparison_id != candidate.comparison_id
            or self.challenger_id != candidate.challenger_id
            or self.proposal_id != candidate.proposal_id
            or self.model_version_id != candidate.model_version_id
            or self.plan_id != comparison.plan_id
            or self.preparation_run_id != comparison.preparation_run_id
            or transition.organization_id != self.organization_id
            or transition.project_id != self.project_id
            or transition.candidate_id != self.candidate_id
            or transition.comparison_id != self.comparison_id
            or transition.model_version_id != self.model_version_id
        ):
            raise ValueError("retrained package lineage does not match its candidate")
        if (
            self.incumbent_package_sha256 != contract_fingerprint(incumbent)
            or comparison.incumbent_package_sha256
            != self.incumbent_package_sha256
            or comparison.incumbent_deployment_id != incumbent.deployment_id
            or comparison.incumbent_model_version_id != incumbent.model_version_id
            or incumbent.organization_id != self.organization_id
            or incumbent.project_id != self.project_id
            or incumbent.plan_id != self.plan_id
            or incumbent.preparation_run_id != self.preparation_run_id
            or incumbent.prepared_manifest_sha256 != self.prepared_manifest_sha256
            or comparison.prepared_manifest_sha256 != self.prepared_manifest_sha256
            or incumbent.transformer_sha256 != self.transformer_sha256
        ):
            raise ValueError("retrained package incumbent lineage is inconsistent")
        if (
            self.source_model_sha256 != candidate.model_artifact.sha256
            or self.source_model_clone.sha256 != self.source_model_sha256
            or self.source_model_clone.byte_size != candidate.model_artifact.byte_size
            or self.source_model_clone.media_type != "application/zip"
            or self.source_signature_sha256 != _signature_sha256(self.signature)
            or self.signature.model_version_id != self.model_version_id
            or self.signature.engine_version != comparison.engine_version
            or self.signature.selected_model_name != comparison.selected_model_name
            or self.signature.selected_threshold != comparison.selected_threshold
            or [item.name for item in self.signature.inputs] != self.feature_columns
        ):
            raise ValueError("retrained package model or signature evidence is inconsistent")
        if len(set(self.serving_input_columns)) != len(self.serving_input_columns):
            raise ValueError("serving input columns must be unique")
        prefix = deployment_artifact_prefix(
            self.organization_id,
            self.project_id,
            self.deployment_id,
        )
        if self.manifest_uri != f"{prefix}manifest.json":
            raise ValueError("retrained package manifest URI is not canonical")
        if (
            self.source_model_clone.uri != f"{prefix}source-model.zip"
            or self.package_artifact.uri != f"{prefix}model.bento"
            or self.package_artifact.media_type != "application/vnd.bentoml.bento"
            or self.parity_artifact.uri != f"{prefix}parity.json"
            or self.parity_artifact.media_type != "application/json"
        ):
            raise ValueError("retrained package artifact URI or media type is not canonical")
        return self


__all__ = ["RetrainedModelPackageManifest"]
