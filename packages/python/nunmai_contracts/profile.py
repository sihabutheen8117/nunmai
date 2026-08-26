"""Deterministic, row-value-free tabular profile contracts."""

from datetime import datetime
from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from nunmai_contracts.source_snapshot import (
    ID,
    LogicalType,
    SHA256,
    SnapshotManifest,
    SourceDefinition,
    contract_fingerprint,
)


class StrictModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        allow_inf_nan=False,
    )


class ProfileWarningCode(StrEnum):
    EMPTY_DATASET = "empty_dataset"
    CONSTANT_COLUMN = "constant_column"
    HIGH_MISSINGNESS = "high_missingness"
    POTENTIAL_IDENTIFIER = "potential_identifier"


class ColumnProfile(StrictModel):
    name: str = Field(min_length=1, max_length=200)
    ordinal: int = Field(ge=0)
    logical_type: LogicalType
    nullable: bool
    null_count: int = Field(ge=0)
    null_fraction: float = Field(ge=0, le=1)
    distinct_count: int = Field(ge=0)
    distinct_fraction: float = Field(ge=0, le=1)
    minimum: float | None = None
    maximum: float | None = None
    mean: float | None = None
    minimum_string_length: int | None = Field(default=None, ge=0)
    maximum_string_length: int | None = Field(default=None, ge=0)
    mean_string_length: float | None = Field(default=None, ge=0)
    constant: bool
    potential_identifier: bool

    @model_validator(mode="after")
    def validate_type_specific_statistics(self) -> Self:
        numeric = self.logical_type in {LogicalType.INTEGER, LogicalType.NUMBER}
        numeric_values = (self.minimum, self.maximum, self.mean)
        if not numeric and any(value is not None for value in numeric_values):
            raise ValueError("numeric statistics require an integer or number column")
        if (
            self.minimum is not None
            and self.maximum is not None
            and self.minimum > self.maximum
        ):
            raise ValueError("minimum cannot exceed maximum")

        string_values = (
            self.minimum_string_length,
            self.maximum_string_length,
            self.mean_string_length,
        )
        if self.logical_type != LogicalType.STRING and any(
            value is not None for value in string_values
        ):
            raise ValueError("string-length statistics require a string column")
        if (
            self.minimum_string_length is not None
            and self.maximum_string_length is not None
            and self.minimum_string_length > self.maximum_string_length
        ):
            raise ValueError("minimum string length cannot exceed maximum string length")
        return self


class ProfileWarning(StrictModel):
    code: ProfileWarningCode
    column_name: str | None = Field(default=None, min_length=1, max_length=200)
    message: str = Field(min_length=1, max_length=300)

    @model_validator(mode="after")
    def validate_scope(self) -> Self:
        if self.code == ProfileWarningCode.EMPTY_DATASET:
            if self.column_name is not None:
                raise ValueError("empty-dataset warnings cannot name a column")
        elif self.column_name is None:
            raise ValueError("column warnings require column_name")
        return self


class TabularProfile(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    profile_id: str = Field(pattern=rf"^pro_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    dataset_version_id: str = Field(pattern=rf"^dsv_{ID}$")
    run_id: str = Field(pattern=rf"^run_{ID}$")
    snapshot_manifest_sha256: str = Field(pattern=SHA256)
    profile_uri: str = Field(min_length=1, max_length=1000)
    created_at: datetime
    created_by: str = Field(pattern=rf"^(usr|svc)_{ID}$")
    profiler_name: str = Field(min_length=1, max_length=100)
    profiler_version: str = Field(min_length=1, max_length=50)
    row_count: int = Field(ge=0)
    column_count: int = Field(ge=1)
    columns: list[ColumnProfile] = Field(min_length=1)
    warnings: list[ProfileWarning] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_profile(self) -> Self:
        if self.created_at.tzinfo is None:
            raise ValueError("created_at must be timezone-aware")
        if self.profile_uri != profile_artifact_uri(
            self.organization_id,
            self.project_id,
            self.profile_id,
        ):
            raise ValueError("profile_uri must use the canonical tenant profile path")
        if self.column_count != len(self.columns):
            raise ValueError("column_count must equal the number of column profiles")
        names = [column.name.casefold() for column in self.columns]
        ordinals = [column.ordinal for column in self.columns]
        if len(set(names)) != len(names) or ordinals != list(range(len(self.columns))):
            raise ValueError("profile column names must be unique and ordinals contiguous")
        for column in self.columns:
            non_null_count = self.row_count - column.null_count
            if non_null_count < 0 or column.distinct_count > non_null_count:
                raise ValueError("column counts cannot exceed the profile row count")
            expected_null = column.null_count / self.row_count if self.row_count else 0.0
            expected_distinct = (
                column.distinct_count / non_null_count if non_null_count else 0.0
            )
            if abs(column.null_fraction - expected_null) > 1e-12:
                raise ValueError("null_fraction does not match row and null counts")
            if abs(column.distinct_fraction - expected_distinct) > 1e-12:
                raise ValueError("distinct_fraction does not match non-null counts")
        warning_keys = [(item.code, item.column_name) for item in self.warnings]
        if len(set(warning_keys)) != len(warning_keys):
            raise ValueError("profile warnings must be unique by code and column")
        return self


class SnapshotProfileResult(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    source: SourceDefinition
    snapshot: SnapshotManifest
    profile: TabularProfile

    @model_validator(mode="after")
    def validate_lineage(self) -> Self:
        common = ("organization_id", "project_id")
        if any(
            getattr(self.source, field) != getattr(self.snapshot, field)
            or getattr(self.source, field) != getattr(self.profile, field)
            for field in common
        ):
            raise ValueError("source, snapshot, and profile tenant scope must match")
        if self.source.source_id != self.snapshot.source_id:
            raise ValueError("source and snapshot source_id must match")
        if self.snapshot.dataset_version_id != self.profile.dataset_version_id:
            raise ValueError("snapshot and profile dataset_version_id must match")
        if self.snapshot.run_id != self.profile.run_id:
            raise ValueError("snapshot and profile run_id must match")
        if self.snapshot.total_row_count != self.profile.row_count:
            raise ValueError("snapshot and profile row counts must match")
        if self.profile.snapshot_manifest_sha256 != contract_fingerprint(self.snapshot):
            raise ValueError("profile must fingerprint the exact snapshot manifest")
        return self


def profile_artifact_uri(
    organization_id: str,
    project_id: str,
    profile_id: str,
) -> str:
    return (
        f"nunmai://tenants/{organization_id}/projects/{project_id}/"
        f"profile/{profile_id}/profile.json"
    )
