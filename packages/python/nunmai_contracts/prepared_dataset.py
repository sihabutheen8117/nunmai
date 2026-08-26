"""Immutable evidence contract for an approved prepared tabular dataset."""

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from nunmai_contracts.source_snapshot import ID, SHA256

ApprovalDecisionID = Annotated[str, Field(pattern=rf"^apd_{ID}$")]
Fingerprint = Annotated[str, Field(pattern=SHA256)]


class StrictModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        allow_inf_nan=False,
    )


class PreparedPartitionKind(StrEnum):
    TRAIN = "train"
    VALIDATION = "validation"
    TEST = "test"


class PreparedArtifact(StrictModel):
    uri: str = Field(min_length=1, max_length=1000)
    media_type: Literal[
        "application/vnd.apache.parquet",
        "application/json",
    ]
    byte_size: int = Field(gt=0)
    sha256: str = Field(pattern=SHA256)


class PreparedPartition(PreparedArtifact):
    media_type: Literal["application/vnd.apache.parquet"] = (
        "application/vnd.apache.parquet"
    )
    kind: PreparedPartitionKind
    row_count: int = Field(gt=0)
    positive_count: int = Field(ge=0)
    negative_count: int = Field(ge=0)

    @model_validator(mode="after")
    def validate_counts(self) -> Self:
        if self.positive_count + self.negative_count != self.row_count:
            raise ValueError("partition class counts must equal row_count")
        if not self.positive_count or not self.negative_count:
            raise ValueError("every partition must contain both target classes")
        return self


class PreparedFeatureLineage(StrictModel):
    source_column: str = Field(min_length=1, max_length=200)
    output_columns: list[str] = Field(min_length=1, max_length=1000)
    transformation: Literal["numeric", "ordinal", "one_hot"]

    @model_validator(mode="after")
    def validate_outputs(self) -> Self:
        if len(set(self.output_columns)) != len(self.output_columns):
            raise ValueError("feature output columns must be unique")
        return self


class QualityCheckResult(StrictModel):
    expectation: str = Field(min_length=1, max_length=200)
    columns: list[str] = Field(default_factory=list, max_length=100)
    passed: Literal[True] = True
    observed: dict[str, str | int | float | bool] = Field(default_factory=dict)


class PreparedDatasetManifest(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    preparation_run_id: str = Field(pattern=rf"^run_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    plan_id: str = Field(pattern=rf"^pln_{ID}$")
    dataset_version_id: str = Field(pattern=rf"^dsv_{ID}$")
    profile_id: str = Field(pattern=rf"^pro_{ID}$")
    approval_id: str = Field(pattern=rf"^apr_{ID}$")
    plan_sha256: str = Field(pattern=SHA256)
    snapshot_manifest_sha256: str = Field(pattern=SHA256)
    profile_sha256: str = Field(pattern=SHA256)
    approval_request_sha256: str = Field(pattern=SHA256)
    approval_decision_ids: list[ApprovalDecisionID] = Field(min_length=1, max_length=10)
    approval_decision_sha256s: list[Fingerprint] = Field(min_length=1, max_length=10)
    source_row_count: int = Field(gt=0)
    excluded_row_count: int = Field(ge=0)
    output_row_count: int = Field(gt=0)
    target_column: str = Field(min_length=1, max_length=200)
    entity_columns: list[str] = Field(min_length=1, max_length=10)
    as_of_column: str | None = Field(default=None, min_length=1, max_length=200)
    feature_columns: list[str] = Field(min_length=1, max_length=2000)
    feature_lineage: list[PreparedFeatureLineage] = Field(min_length=1, max_length=500)
    quality_checks: list[QualityCheckResult] = Field(min_length=1, max_length=100)
    transformer: PreparedArtifact
    partitions: list[PreparedPartition] = Field(min_length=3, max_length=3)
    manifest_uri: str = Field(min_length=1, max_length=1000)
    code_image_digest: str = Field(pattern=rf"^sha256:[0-9a-f]{{64}}$")
    authorized_at: datetime
    created_at: datetime
    created_by: str = Field(pattern=rf"^(usr|svc)_{ID}$")

    @model_validator(mode="after")
    def validate_manifest(self) -> Self:
        if self.authorized_at.tzinfo is None or self.created_at.tzinfo is None:
            raise ValueError("prepared dataset timestamps must be timezone-aware")
        if self.created_at < self.authorized_at:
            raise ValueError("created_at cannot precede authorization")
        if len(self.approval_decision_ids) != len(self.approval_decision_sha256s):
            raise ValueError("approval decision IDs and fingerprints must align")
        if len(set(self.approval_decision_ids)) != len(self.approval_decision_ids):
            raise ValueError("approval decision IDs must be unique")
        kinds = [partition.kind for partition in self.partitions]
        if set(kinds) != set(PreparedPartitionKind) or len(set(kinds)) != 3:
            raise ValueError("prepared dataset requires train, validation, and test")
        if self.output_row_count != sum(item.row_count for item in self.partitions):
            raise ValueError("output_row_count must equal partition rows")
        if self.source_row_count != self.output_row_count + self.excluded_row_count:
            raise ValueError("source rows must equal output plus excluded rows")
        if len(set(self.feature_columns)) != len(self.feature_columns):
            raise ValueError("prepared feature columns must be unique")
        lineage_outputs = [
            name for feature in self.feature_lineage for name in feature.output_columns
        ]
        if lineage_outputs != self.feature_columns:
            raise ValueError("feature lineage outputs must exactly match feature_columns")
        prefix = prepared_artifact_prefix(
            self.organization_id,
            self.project_id,
            self.plan_id,
            self.preparation_run_id,
        )
        if self.manifest_uri != f"{prefix}manifest.json":
            raise ValueError("manifest_uri must use the canonical prepared path")
        if self.transformer.uri != f"{prefix}transformer.json":
            raise ValueError("transformer must use the canonical prepared path")
        if self.transformer.media_type != "application/json":
            raise ValueError("transformer artifact must be JSON")
        expected_partition_uris = {
            kind: f"{prefix}partitions/{kind}.parquet"
            for kind in PreparedPartitionKind
        }
        if any(
            partition.uri != expected_partition_uris[partition.kind]
            for partition in self.partitions
        ):
            raise ValueError("partition artifact URI is not canonical")
        return self


def prepared_artifact_prefix(
    organization_id: str,
    project_id: str,
    plan_id: str,
    preparation_run_id: str,
) -> str:
    return (
        f"nunmai://tenants/{organization_id}/projects/{project_id}/"
        f"prepared/{plan_id}/{preparation_run_id}/"
    )
