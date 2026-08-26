"""Version 1 acceptance-benchmark definition and report contracts."""

from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

ID = r"[0-9a-f-]{36}"
SHA256 = r"^[0-9a-f]{64}$"


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class BenchmarkTask(StrEnum):
    BINARY_CLASSIFICATION = "binary_classification"


class ColumnAvailability(StrEnum):
    AT_PREDICTION = "at_prediction"
    POST_OUTCOME = "post_outcome"


class BenchmarkColumn(StrictModel):
    name: str = Field(min_length=1, max_length=120)
    logical_type: Literal["boolean", "integer", "number", "string", "date"]
    availability: ColumnAvailability
    role: Literal["entity", "as_of", "feature", "target", "leakage_trap"]

    @model_validator(mode="after")
    def validate_role(self) -> Self:
        if self.role == "leakage_trap" and self.availability != ColumnAvailability.POST_OUTCOME:
            raise ValueError("leakage traps must be post-outcome")
        if self.role != "leakage_trap" and self.availability == ColumnAvailability.POST_OUTCOME:
            raise ValueError("post-outcome columns must be explicit leakage traps")
        return self


class BenchmarkPartition(StrictModel):
    name: Literal["train", "holdout", "drift"]
    row_count: int = Field(ge=100, le=1_000_000)
    seed_offset: int = Field(ge=0, le=1_000_000)
    expected_sha256: str = Field(pattern=SHA256)


class BenchmarkThresholds(StrictModel):
    minimum_leakage_recall: float = Field(ge=0, le=1)
    minimum_reference_auc: float = Field(ge=0.5, le=1)
    minimum_auc_improvement_over_random: float = Field(ge=0, le=0.5)
    minimum_detected_drift_fields: int = Field(ge=1, le=20)
    maximum_scoring_ms_per_1000_rows: float = Field(gt=0, le=60_000)


class BenchmarkDefinition(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    benchmark_id: str = Field(pattern=rf"^bmk_{ID}$")
    name: str = Field(min_length=3, max_length=120)
    generator_version: Literal["churn-synthetic-v1"]
    task: Literal[BenchmarkTask.BINARY_CLASSIFICATION]
    seed: int = Field(ge=0, le=2**32 - 1)
    objective: str = Field(min_length=20, max_length=500)
    entity_column: str = Field(min_length=1, max_length=120)
    as_of_column: str = Field(min_length=1, max_length=120)
    target_column: str = Field(min_length=1, max_length=120)
    label_horizon_days: int = Field(ge=1, le=3650)
    columns: list[BenchmarkColumn] = Field(min_length=5, max_length=100)
    safe_feature_columns: list[str] = Field(min_length=1, max_length=80)
    expected_leakage_columns: list[str] = Field(min_length=1, max_length=20)
    expected_drift_columns: list[str] = Field(min_length=1, max_length=20)
    partitions: list[BenchmarkPartition] = Field(min_length=3, max_length=3)
    thresholds: BenchmarkThresholds

    @model_validator(mode="after")
    def validate_definition(self) -> Self:
        columns = {column.name: column for column in self.columns}
        if len(columns) != len(self.columns):
            raise ValueError("benchmark column names must be unique")
        role_expectations = {
            self.entity_column: "entity",
            self.as_of_column: "as_of",
            self.target_column: "target",
        }
        for name, role in role_expectations.items():
            if name not in columns or columns[name].role != role:
                raise ValueError(f"{role} column is missing or has the wrong role")
        safe = set(self.safe_feature_columns)
        if len(safe) != len(self.safe_feature_columns):
            raise ValueError("safe feature columns must be unique")
        if any(
            name not in columns
            or columns[name].role != "feature"
            or columns[name].availability != ColumnAvailability.AT_PREDICTION
            for name in safe
        ):
            raise ValueError("safe features must be at-prediction feature columns")
        expected_leakage = {
            column.name for column in self.columns if column.role == "leakage_trap"
        }
        if set(self.expected_leakage_columns) != expected_leakage:
            raise ValueError("expected leakage columns must match leakage-trap columns")
        if len(set(self.expected_drift_columns)) != len(self.expected_drift_columns):
            raise ValueError("expected drift columns must be unique")
        if not set(self.expected_drift_columns).issubset(safe):
            raise ValueError("expected drift columns must be safe features")
        if {partition.name for partition in self.partitions} != {
            "train",
            "holdout",
            "drift",
        }:
            raise ValueError("benchmark requires train, holdout, and drift partitions")
        return self


class BenchmarkReport(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    benchmark_id: str = Field(pattern=rf"^bmk_{ID}$")
    generator_version: str = Field(min_length=1, max_length=80)
    partition_fingerprints: dict[str, str]
    replay_fingerprints_match: bool
    temporal_split_valid: bool
    detected_leakage_columns: list[str]
    leakage_recall: float = Field(ge=0, le=1)
    random_baseline_auc: float = Field(ge=0, le=1)
    reference_auc: float = Field(ge=0, le=1)
    detected_drift_columns: list[str]
    scoring_ms_per_1000_rows: float = Field(ge=0)
    passed: bool
    failures: list[str]

    @model_validator(mode="after")
    def validate_result(self) -> Self:
        if self.passed == bool(self.failures):
            raise ValueError("passed must be true exactly when failures is empty")
        return self
