"""Append-only evidence for explicitly discovered immutable artifact orphans."""

from __future__ import annotations

from datetime import datetime, timedelta
from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


ID = r"[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
SHA256 = r"^[0-9a-f]{64}$"
MINIMUM_ORPHAN_RETENTION = timedelta(hours=24)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ArtifactOrphanReason(StrEnum):
    DELAYED_LABEL_PUBLICATION_RACE = "delayed_label_publication_race"
    PARTIAL_PUBLICATION = "partial_publication"
    ABANDONED_STAGING = "abandoned_staging"


class ArtifactOrphanResolutionOutcome(StrEnum):
    DELETED = "deleted"
    ALREADY_MISSING = "already_missing"
    RETAINED_REFERENCE = "retained_reference"
    BLOCKED_FINGERPRINT_MISMATCH = "blocked_fingerprint_mismatch"


class ArtifactOrphanCandidate(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    orphan_id: str = Field(pattern=rf"^obj_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    artifact_uri: str = Field(min_length=1, max_length=2000)
    artifact_sha256: str = Field(pattern=SHA256)
    byte_size: int = Field(ge=1)
    reason: ArtifactOrphanReason
    source_resource_type: Literal[
        "label_batch", "run", "dataset_version"
    ] = "label_batch"
    source_resource_id: str = Field(
        pattern=rf"^(lbl|run|dsv)_{ID}$"
    )
    discovered_at: datetime
    delete_after: datetime
    created_by: str = Field(pattern=rf"^svc_{ID}$")

    @model_validator(mode="after")
    def validate_candidate(self) -> Self:
        if self.discovered_at.tzinfo is None or self.delete_after.tzinfo is None:
            raise ValueError("artifact retention timestamps must be timezone-aware")
        if self.delete_after < self.discovered_at + MINIMUM_ORPHAN_RETENTION:
            raise ValueError("orphan deletion requires at least 24 hours of retention")
        prefix = (
            f"nunmai://tenants/{self.organization_id}/projects/{self.project_id}/"
        )
        if not self.artifact_uri.startswith(prefix):
            raise ValueError("orphan artifact URI must match its tenant and project")
        expected_prefix = {
            "label_batch": "lbl_",
            "run": "run_",
            "dataset_version": "dsv_",
        }[self.source_resource_type]
        if not self.source_resource_id.startswith(expected_prefix):
            raise ValueError("orphan source type and identifier do not match")
        return self


class ArtifactOrphanResolution(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    resolution_id: str = Field(pattern=rf"^obj_{ID}$")
    orphan_id: str = Field(pattern=rf"^obj_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    candidate_sha256: str = Field(pattern=SHA256)
    outcome: ArtifactOrphanResolutionOutcome
    artifact_deleted: bool
    resolved_at: datetime
    created_by: str = Field(pattern=rf"^svc_{ID}$")

    @model_validator(mode="after")
    def validate_resolution(self) -> Self:
        if self.resolved_at.tzinfo is None:
            raise ValueError("artifact resolution timestamp must be timezone-aware")
        if self.artifact_deleted != (
            self.outcome == ArtifactOrphanResolutionOutcome.DELETED
        ):
            raise ValueError("artifact_deleted must match the resolution outcome")
        return self


class ArtifactSweepReport(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    evaluated_at: datetime
    candidate_count: int = Field(ge=0)
    deleted_count: int = Field(ge=0)
    missing_count: int = Field(ge=0)
    retained_reference_count: int = Field(ge=0)
    fingerprint_mismatch_count: int = Field(ge=0)
    resolution_ids: list[str]

    @model_validator(mode="after")
    def validate_report(self) -> Self:
        if self.evaluated_at.tzinfo is None:
            raise ValueError("sweep timestamp must be timezone-aware")
        total = (
            self.deleted_count
            + self.missing_count
            + self.retained_reference_count
            + self.fingerprint_mismatch_count
        )
        if total != self.candidate_count or len(self.resolution_ids) != total:
            raise ValueError("artifact sweep counts must reconcile")
        return self
