"""Phase 0 domain and API models."""

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field
from nunmai_contracts.governance import AuditEventContract


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ProjectStatus(StrEnum):
    DRAFT = "draft"
    ACTIVE = "active"
    ARCHIVED = "archived"


class ProjectCreate(StrictModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)
    prediction_goal: str | None = Field(default=None, max_length=500)


class Project(StrictModel):
    id: str
    organization_id: str
    name: str
    description: str
    prediction_goal: str | None
    status: ProjectStatus
    created_at: datetime
    created_by: str
    schema_version: str = "1.0.0"


AuditEvent = AuditEventContract


class HealthResponse(StrictModel):
    status: str
    service: str = "nunmai-control-plane"
    version: str = "0.1.0"
    contract_version: str = "1.0.0"
    checked_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
