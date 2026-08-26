"""Deterministic, row-value-free profiling of immutable Parquet snapshots."""

from collections.abc import Callable
from datetime import UTC, datetime
import json
import math

import pyarrow as pa
import pyarrow.compute as compute
import pyarrow.parquet as parquet

from nunmai_adapters.artifacts import ArtifactStore
from nunmai_adapters.csv_snapshot import _logical_type
from nunmai_contracts.profile import (
    ColumnProfile,
    ProfileWarning,
    ProfileWarningCode,
    TabularProfile,
    profile_artifact_uri,
)
from nunmai_contracts.source_snapshot import SnapshotManifest, contract_fingerprint


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _finite_float(value: object) -> float | None:
    if value is None:
        return None
    converted = float(value)
    return converted if math.isfinite(converted) else None


def _column_profile(column: pa.ChunkedArray, field: pa.Field, ordinal: int) -> ColumnProfile:
    logical_type = _logical_type(field.type)
    row_count = len(column)
    null_count = column.null_count
    non_null = compute.drop_null(column)
    non_null_count = len(non_null)
    distinct_count = int(compute.count_distinct(non_null).as_py() or 0)
    null_fraction = null_count / row_count if row_count else 0.0
    distinct_fraction = distinct_count / non_null_count if non_null_count else 0.0

    minimum = maximum = mean = None
    if logical_type.value in {"integer", "number"} and non_null_count:
        values = non_null
        if pa.types.is_floating(field.type):
            values = compute.filter(values, compute.is_finite(values))
        if len(values):
            extrema = compute.min_max(values).as_py()
            minimum = _finite_float(extrema["min"])
            maximum = _finite_float(extrema["max"])
            mean = _finite_float(compute.mean(values).as_py())

    minimum_length = maximum_length = None
    mean_length = None
    if logical_type.value == "string" and non_null_count:
        lengths = compute.utf8_length(non_null)
        extrema = compute.min_max(lengths).as_py()
        minimum_length = int(extrema["min"])
        maximum_length = int(extrema["max"])
        mean_length = _finite_float(compute.mean(lengths).as_py())

    constant = non_null_count > 0 and distinct_count <= 1
    potential_identifier = (
        non_null_count >= 20 and null_count == 0 and distinct_fraction >= 0.98
    )
    return ColumnProfile(
        name=field.name,
        ordinal=ordinal,
        logical_type=logical_type,
        nullable=null_count > 0,
        null_count=null_count,
        null_fraction=null_fraction,
        distinct_count=distinct_count,
        distinct_fraction=distinct_fraction,
        minimum=minimum,
        maximum=maximum,
        mean=mean,
        minimum_string_length=minimum_length,
        maximum_string_length=maximum_length,
        mean_string_length=mean_length,
        constant=constant,
        potential_identifier=potential_identifier,
    )


def _warnings(row_count: int, columns: list[ColumnProfile]) -> list[ProfileWarning]:
    warnings: list[ProfileWarning] = []
    if row_count == 0:
        warnings.append(
            ProfileWarning(
                code=ProfileWarningCode.EMPTY_DATASET,
                message="The dataset contains columns but no data rows.",
            )
        )
    for column in columns:
        if column.constant:
            warnings.append(
                ProfileWarning(
                    code=ProfileWarningCode.CONSTANT_COLUMN,
                    column_name=column.name,
                    message="The column has only one distinct non-null value.",
                )
            )
        if column.null_fraction >= 0.5:
            warnings.append(
                ProfileWarning(
                    code=ProfileWarningCode.HIGH_MISSINGNESS,
                    column_name=column.name,
                    message="At least half of the column values are missing.",
                )
            )
        if column.potential_identifier:
            warnings.append(
                ProfileWarning(
                    code=ProfileWarningCode.POTENTIAL_IDENTIFIER,
                    column_name=column.name,
                    message="The column is nearly unique and may be an entity identifier.",
                )
            )
    return warnings


def _profile_bytes(profile: TabularProfile) -> bytes:
    return (
        json.dumps(
            profile.model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
        )
        + "\n"
    ).encode("utf-8")


class TabularProfiler:
    name = "nunmai.tabular-profile"
    version = "1.0.0"

    def __init__(
        self,
        artifact_store: ArtifactStore,
        *,
        created_by: str = "svc_00000000-0000-4000-8000-000000000002",
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self.artifact_store = artifact_store
        self.created_by = created_by
        self.clock = clock

    def create_profile(
        self,
        snapshot: SnapshotManifest,
        profile_id: str,
    ) -> TabularProfile:
        uri = profile_artifact_uri(
            snapshot.organization_id,
            snapshot.project_id,
            profile_id,
        )
        if self.artifact_store.exists(uri):
            existing = TabularProfile.model_validate_json(
                self.artifact_store.read_bytes(uri)
            )
            if (
                existing.dataset_version_id != snapshot.dataset_version_id
                or existing.snapshot_manifest_sha256 != contract_fingerprint(snapshot)
            ):
                raise ValueError("existing profile does not match the requested snapshot")
            return existing

        tables = [
            parquet.read_table(pa.BufferReader(self.artifact_store.read_bytes(artifact.uri)))
            for asset in snapshot.assets
            for artifact in asset.artifacts
        ]
        if not tables:
            raise ValueError("snapshot has no Parquet artifacts")
        try:
            table = pa.concat_tables(tables) if len(tables) > 1 else tables[0]
        except pa.ArrowInvalid as exc:
            raise ValueError("snapshot Parquet artifact schemas do not match") from exc
        table = table.replace_schema_metadata(None)
        columns = [
            _column_profile(table.column(index), field, index)
            for index, field in enumerate(table.schema)
        ]
        profile = TabularProfile(
            profile_id=profile_id,
            organization_id=snapshot.organization_id,
            project_id=snapshot.project_id,
            dataset_version_id=snapshot.dataset_version_id,
            run_id=snapshot.run_id,
            snapshot_manifest_sha256=contract_fingerprint(snapshot),
            profile_uri=uri,
            created_at=self.clock(),
            created_by=self.created_by,
            profiler_name=self.name,
            profiler_version=self.version,
            row_count=table.num_rows,
            column_count=table.num_columns,
            columns=columns,
            warnings=_warnings(table.num_rows, columns),
        )
        self.artifact_store.put_immutable(uri, _profile_bytes(profile))
        return profile
