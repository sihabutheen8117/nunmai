"""Version 1 source, snapshot-plan, and immutable-manifest contracts."""

from datetime import datetime
from enum import StrEnum
import hashlib
import json
import re
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

ID = r"[0-9a-f-]{36}"
SAFE_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]{0,62}$")
SHA256_BODY = r"[0-9a-f]{64}"
SHA256 = rf"^{SHA256_BODY}$"


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SourceKind(StrEnum):
    FILE = "file"
    POSTGRESQL = "postgresql"


class FileFormat(StrEnum):
    CSV = "csv"
    PARQUET = "parquet"


class SslMode(StrEnum):
    REQUIRE = "require"
    VERIFY_CA = "verify-ca"
    VERIFY_FULL = "verify-full"


class ExtractionMode(StrEnum):
    FULL = "full"
    INCREMENTAL = "incremental"


class LogicalType(StrEnum):
    BOOLEAN = "boolean"
    INTEGER = "integer"
    NUMBER = "number"
    STRING = "string"
    DATE = "date"
    DATETIME = "datetime"
    BINARY = "binary"
    JSON = "json"
    UNKNOWN = "unknown"


class CsvOptions(StrictModel):
    delimiter: str = Field(default=",", min_length=1, max_length=1)
    quote_character: str = Field(default='"', min_length=1, max_length=1)
    encoding: Literal["utf-8", "utf-8-sig"] = "utf-8"
    has_header: bool = True

    @model_validator(mode="after")
    def distinct_delimiters(self) -> Self:
        if self.delimiter == self.quote_character:
            raise ValueError("CSV delimiter and quote character must differ")
        if self.delimiter in {"\r", "\n", "\x00"}:
            raise ValueError("CSV delimiter cannot be a control character")
        return self


class FileSource(StrictModel):
    kind: Literal[SourceKind.FILE] = SourceKind.FILE
    source_id: str = Field(pattern=rf"^src_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    display_name: str = Field(min_length=1, max_length=120)
    object_uri: str = Field(min_length=1, max_length=800)
    file_format: FileFormat
    content_sha256: str = Field(pattern=SHA256)
    byte_size: int = Field(ge=0)
    csv_options: CsvOptions | None = None

    @model_validator(mode="after")
    def validate_file_source(self) -> Self:
        expected_prefix = (
            f"nunmai://tenants/{self.organization_id}/projects/{self.project_id}/"
            f"uploads/{self.source_id}/"
        )
        if not self.object_uri.startswith(expected_prefix):
            raise ValueError("file object_uri must use its tenant/project/source upload prefix")
        if ".." in self.object_uri or "\\" in self.object_uri:
            raise ValueError("file object_uri cannot contain traversal segments")
        if self.file_format == FileFormat.CSV and self.csv_options is None:
            raise ValueError("CSV sources require csv_options")
        if self.file_format == FileFormat.PARQUET and self.csv_options is not None:
            raise ValueError("Parquet sources cannot define csv_options")
        return self


class PostgreSQLSource(StrictModel):
    kind: Literal[SourceKind.POSTGRESQL] = SourceKind.POSTGRESQL
    source_id: str = Field(pattern=rf"^src_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    display_name: str = Field(min_length=1, max_length=120)
    credential_reference: str = Field(pattern=rf"^crd_{ID}$")
    database: str = Field(min_length=1, max_length=128)
    allowed_schemas: list[str] = Field(min_length=1, max_length=32)
    ssl_mode: SslMode = SslMode.VERIFY_FULL

    @model_validator(mode="after")
    def validate_postgresql_source(self) -> Self:
        if any(ord(character) < 32 for character in self.database):
            raise ValueError("database cannot contain control characters")
        if any(not SAFE_IDENTIFIER.fullmatch(schema) for schema in self.allowed_schemas):
            raise ValueError("allowed_schemas contains an unsupported identifier")
        if len(set(self.allowed_schemas)) != len(self.allowed_schemas):
            raise ValueError("allowed_schemas must be unique")
        return self


SourceDefinition = Annotated[
    FileSource | PostgreSQLSource,
    Field(discriminator="kind"),
]


class SourceContract(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    source: SourceDefinition


class FileAssetLocator(StrictModel):
    kind: Literal["file"] = "file"
    object_uri: str = Field(min_length=1, max_length=800)


class PostgreSQLTableLocator(StrictModel):
    kind: Literal["postgresql_table"] = "postgresql_table"
    schema_name: str = Field(min_length=1, max_length=63)
    table_name: str = Field(min_length=1, max_length=63)

    @model_validator(mode="after")
    def validate_identifiers(self) -> Self:
        if not SAFE_IDENTIFIER.fullmatch(self.schema_name):
            raise ValueError("schema_name is outside the supported MVP identifier subset")
        if not SAFE_IDENTIFIER.fullmatch(self.table_name):
            raise ValueError("table_name is outside the supported MVP identifier subset")
        return self


AssetLocator = Annotated[
    FileAssetLocator | PostgreSQLTableLocator,
    Field(discriminator="kind"),
]


class ColumnDefinition(StrictModel):
    name: str = Field(min_length=1, max_length=200)
    logical_type: LogicalType
    nullable: bool
    ordinal: int = Field(ge=0)


class DiscoveredAsset(StrictModel):
    asset_id: str = Field(pattern=rf"^ast_{ID}$")
    display_name: str = Field(min_length=1, max_length=200)
    locator: AssetLocator
    columns: list[ColumnDefinition] = Field(default_factory=list)
    estimated_row_count: int | None = Field(default=None, ge=0)
    estimated_byte_size: int | None = Field(default=None, ge=0)
    supports_incremental: bool = False

    @model_validator(mode="after")
    def unique_columns(self) -> Self:
        names = [column.name.casefold() for column in self.columns]
        ordinals = [column.ordinal for column in self.columns]
        if len(set(names)) != len(names) or len(set(ordinals)) != len(ordinals):
            raise ValueError("discovered column names and ordinals must be unique")
        return self


class ConnectionTestResult(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    source_id: str = Field(pattern=rf"^src_{ID}$")
    adapter_name: str = Field(min_length=1, max_length=100)
    adapter_version: str = Field(min_length=1, max_length=50)
    checked_at: datetime
    latency_ms: int = Field(ge=0)
    status: Literal["reachable"] = "reachable"

    @model_validator(mode="after")
    def timezone_aware(self) -> Self:
        if self.checked_at.tzinfo is None:
            raise ValueError("checked_at must be timezone-aware")
        return self


class DiscoveryResult(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    source_id: str = Field(pattern=rf"^src_{ID}$")
    adapter_name: str = Field(min_length=1, max_length=100)
    adapter_version: str = Field(min_length=1, max_length=50)
    discovered_at: datetime
    assets: list[DiscoveredAsset] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_discovery(self) -> Self:
        if self.discovered_at.tzinfo is None:
            raise ValueError("discovered_at must be timezone-aware")
        ids = [asset.asset_id for asset in self.assets]
        if len(set(ids)) != len(ids):
            raise ValueError("discovered asset IDs must be unique")
        return self


class SnapshotAssetSelection(StrictModel):
    asset_id: str = Field(pattern=rf"^ast_{ID}$")
    locator: AssetLocator
    extraction_mode: ExtractionMode = ExtractionMode.FULL
    watermark_column: str | None = Field(default=None, min_length=1, max_length=200)
    lower_bound_exclusive: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def validate_incremental_selection(self) -> Self:
        if self.extraction_mode == ExtractionMode.INCREMENTAL:
            if self.locator.kind != "postgresql_table":
                raise ValueError("incremental extraction is only supported for PostgreSQL")
            if self.watermark_column is None:
                raise ValueError("incremental extraction requires watermark_column")
        elif self.watermark_column is not None or self.lower_bound_exclusive is not None:
            raise ValueError("full extraction cannot define incremental watermark fields")
        return self


class SnapshotRequest(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    dataset_version_id: str = Field(pattern=rf"^dsv_{ID}$")
    run_id: str = Field(pattern=rf"^run_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    source: SourceDefinition
    assets: list[SnapshotAssetSelection] = Field(min_length=1)
    requested_by: str = Field(pattern=rf"^(usr|svc)_{ID}$")
    correlation_id: str = Field(min_length=1, max_length=120)
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9._:-]{16,200}$")

    @model_validator(mode="after")
    def validate_scope_and_assets(self) -> Self:
        if self.organization_id != self.source.organization_id:
            raise ValueError("request and source organization_id must match")
        if self.project_id != self.source.project_id:
            raise ValueError("request and source project_id must match")

        seen: set[str] = set()
        for selection in self.assets:
            locator_key = json.dumps(selection.locator.model_dump(mode="json"), sort_keys=True)
            if locator_key in seen:
                raise ValueError("snapshot assets must be unique")
            seen.add(locator_key)
            if isinstance(self.source, FileSource):
                if not isinstance(selection.locator, FileAssetLocator):
                    raise ValueError("file sources require file asset locators")
                if selection.locator.object_uri != self.source.object_uri:
                    raise ValueError("file asset locator must match the staged source object")
            else:
                if not isinstance(selection.locator, PostgreSQLTableLocator):
                    raise ValueError("PostgreSQL sources require table locators")
                if selection.locator.schema_name not in self.source.allowed_schemas:
                    raise ValueError("table locator is outside source allowed_schemas")
        return self


class SnapshotPlanAsset(StrictModel):
    asset_id: str = Field(pattern=rf"^ast_{ID}$")
    locator: AssetLocator
    extraction_mode: ExtractionMode
    watermark_column: str | None = None
    lower_bound_exclusive: str | None = None
    output_prefix: str


class SnapshotPlan(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    dataset_version_id: str = Field(pattern=rf"^dsv_{ID}$")
    run_id: str = Field(pattern=rf"^run_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    source_id: str = Field(pattern=rf"^src_{ID}$")
    source_kind: SourceKind
    request_fingerprint: str = Field(pattern=SHA256)
    manifest_uri: str
    assets: list[SnapshotPlanAsset] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_plan_paths_and_kinds(self) -> Self:
        prefix = snapshot_artifact_prefix(
            self.organization_id,
            self.project_id,
            self.dataset_version_id,
        )
        if self.manifest_uri != f"{prefix}manifest.json":
            raise ValueError("snapshot plan manifest_uri must use the canonical path")
        if len({asset.asset_id for asset in self.assets}) != len(self.assets):
            raise ValueError("snapshot plan asset IDs must be unique")
        for index, asset in enumerate(self.assets):
            if asset.output_prefix != f"{prefix}assets/{index:04d}/":
                raise ValueError("snapshot plan asset output_prefix is not canonical")
            if self.source_kind == SourceKind.FILE and asset.locator.kind != "file":
                raise ValueError("file snapshot plans require file locators")
            if (
                self.source_kind == SourceKind.POSTGRESQL
                and asset.locator.kind != "postgresql_table"
            ):
                raise ValueError("PostgreSQL snapshot plans require table locators")
        return self


class AdapterIdentity(StrictModel):
    name: str = Field(min_length=1, max_length=100)
    version: str = Field(min_length=1, max_length=50)
    engine_name: str = Field(min_length=1, max_length=100)
    engine_version: str = Field(min_length=1, max_length=50)


class FileContentWatermark(StrictModel):
    kind: Literal["file_content"] = "file_content"
    content_sha256: str = Field(pattern=SHA256)


class PostgreSQLWatermark(StrictModel):
    kind: Literal["postgresql_snapshot"] = "postgresql_snapshot"
    captured_at: datetime
    watermark_column: str | None = Field(default=None, min_length=1, max_length=200)
    upper_bound_inclusive: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def validate_watermark(self) -> Self:
        if self.captured_at.tzinfo is None:
            raise ValueError("captured_at must be timezone-aware")
        if (self.watermark_column is None) != (self.upper_bound_inclusive is None):
            raise ValueError("watermark column and upper bound must be supplied together")
        return self


SourceWatermark = Annotated[
    FileContentWatermark | PostgreSQLWatermark,
    Field(discriminator="kind"),
]


class SnapshotArtifact(StrictModel):
    uri: str = Field(min_length=1, max_length=1000)
    media_type: Literal["application/vnd.apache.parquet"] = (
        "application/vnd.apache.parquet"
    )
    byte_size: int = Field(gt=0)
    sha256: str = Field(pattern=SHA256)


class SnapshotAssetManifest(StrictModel):
    asset_id: str = Field(pattern=rf"^ast_{ID}$")
    locator: AssetLocator
    row_count: int = Field(ge=0)
    byte_size: int = Field(ge=0)
    columns: list[ColumnDefinition] = Field(min_length=1)
    watermark: SourceWatermark
    artifacts: list[SnapshotArtifact] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_asset_manifest(self) -> Self:
        if self.byte_size != sum(artifact.byte_size for artifact in self.artifacts):
            raise ValueError("asset byte_size must equal the artifact byte-size sum")
        if isinstance(self.locator, FileAssetLocator):
            if not isinstance(self.watermark, FileContentWatermark):
                raise ValueError("file assets require a file-content watermark")
        elif not isinstance(self.watermark, PostgreSQLWatermark):
            raise ValueError("PostgreSQL assets require a PostgreSQL watermark")
        return self


class SnapshotManifest(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    dataset_version_id: str = Field(pattern=rf"^dsv_{ID}$")
    run_id: str = Field(pattern=rf"^run_{ID}$")
    organization_id: str = Field(pattern=rf"^org_{ID}$")
    project_id: str = Field(pattern=rf"^prj_{ID}$")
    source_id: str = Field(pattern=rf"^src_{ID}$")
    request_fingerprint: str = Field(pattern=SHA256)
    adapter: AdapterIdentity
    code_image_digest: str = Field(pattern=rf"^sha256:{SHA256_BODY}$")
    created_at: datetime
    created_by: str = Field(pattern=rf"^(usr|svc)_{ID}$")
    manifest_uri: str
    total_row_count: int = Field(ge=0)
    total_byte_size: int = Field(ge=0)
    assets: list[SnapshotAssetManifest] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_manifest(self) -> Self:
        if self.created_at.tzinfo is None:
            raise ValueError("created_at must be timezone-aware")
        prefix = snapshot_artifact_prefix(
            self.organization_id,
            self.project_id,
            self.dataset_version_id,
        )
        if self.manifest_uri != f"{prefix}manifest.json":
            raise ValueError("manifest_uri must be the canonical immutable manifest path")
        artifacts = [artifact for asset in self.assets for artifact in asset.artifacts]
        asset_ids = [asset.asset_id for asset in self.assets]
        if len(set(asset_ids)) != len(asset_ids):
            raise ValueError("snapshot asset IDs must be unique")
        if any(not artifact.uri.startswith(prefix) for artifact in artifacts):
            raise ValueError("snapshot artifacts must remain under the canonical tenant path")
        if len({artifact.uri for artifact in artifacts}) != len(artifacts):
            raise ValueError("snapshot artifact URIs must be unique")
        if self.total_row_count != sum(asset.row_count for asset in self.assets):
            raise ValueError("total_row_count must equal the asset row-count sum")
        if self.total_byte_size != sum(asset.byte_size for asset in self.assets):
            raise ValueError("total_byte_size must equal the asset byte-size sum")
        return self


def snapshot_artifact_prefix(
    organization_id: str,
    project_id: str,
    dataset_version_id: str,
) -> str:
    """Return the canonical immutable raw-zone path without user-controlled names."""

    return (
        f"nunmai://tenants/{organization_id}/projects/{project_id}/"
        f"raw/{dataset_version_id}/"
    )


def contract_fingerprint(model: BaseModel) -> str:
    """Hash a canonical JSON representation for idempotency and lineage."""

    payload = json.dumps(
        model.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def compile_snapshot_plan(request: SnapshotRequest) -> SnapshotPlan:
    """Compile an engine-neutral, deterministic plan from an approved request."""

    prefix = snapshot_artifact_prefix(
        request.organization_id,
        request.project_id,
        request.dataset_version_id,
    )
    return SnapshotPlan(
        dataset_version_id=request.dataset_version_id,
        run_id=request.run_id,
        organization_id=request.organization_id,
        project_id=request.project_id,
        source_id=request.source.source_id,
        source_kind=request.source.kind,
        request_fingerprint=contract_fingerprint(request),
        manifest_uri=f"{prefix}manifest.json",
        assets=[
            SnapshotPlanAsset(
                asset_id=selection.asset_id,
                locator=selection.locator,
                extraction_mode=selection.extraction_mode,
                watermark_column=selection.watermark_column,
                lower_bound_exclusive=selection.lower_bound_exclusive,
                output_prefix=f"{prefix}assets/{index:04d}/",
            )
            for index, selection in enumerate(request.assets)
        ],
    )
