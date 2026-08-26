"""Truthful CSV-to-Parquet implementation of the source adapter contract."""

from collections.abc import Callable
from datetime import UTC, datetime
import hashlib
import json
from time import perf_counter

import pyarrow as pa
import pyarrow.csv as arrow_csv
import pyarrow.parquet as parquet

from nunmai_adapters.artifacts import ArtifactStore, ArtifactStoreError
from nunmai_adapters.source import (
    AdapterError,
    AdapterErrorCode,
    validate_snapshot_result,
)
from nunmai_contracts.identifiers import idempotent_id
from nunmai_contracts.source_snapshot import (
    AdapterIdentity,
    ColumnDefinition,
    ConnectionTestResult,
    DiscoveredAsset,
    DiscoveryResult,
    FileAssetLocator,
    FileContentWatermark,
    FileSource,
    LogicalType,
    SnapshotArtifact,
    SnapshotAssetManifest,
    SnapshotManifest,
    SnapshotPlan,
    SourceDefinition,
    SourceKind,
)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _logical_type(data_type: pa.DataType) -> LogicalType:
    if pa.types.is_boolean(data_type):
        return LogicalType.BOOLEAN
    if pa.types.is_integer(data_type):
        return LogicalType.INTEGER
    if pa.types.is_floating(data_type) or pa.types.is_decimal(data_type):
        return LogicalType.NUMBER
    if pa.types.is_date(data_type):
        return LogicalType.DATE
    if pa.types.is_timestamp(data_type):
        return LogicalType.DATETIME
    if pa.types.is_binary(data_type) or pa.types.is_large_binary(data_type):
        return LogicalType.BINARY
    if pa.types.is_string(data_type) or pa.types.is_large_string(data_type):
        return LogicalType.STRING
    return LogicalType.UNKNOWN


def _read_csv(source: FileSource, content: bytes) -> pa.Table:
    if not content:
        raise AdapterError(
            AdapterErrorCode.INVALID_CONFIGURATION,
            "The staged CSV is empty.",
            retryable=False,
        )
    options = source.csv_options
    assert options is not None
    try:
        table = arrow_csv.read_csv(
            pa.BufferReader(content),
            read_options=arrow_csv.ReadOptions(
                use_threads=False,
                encoding=options.encoding,
                autogenerate_column_names=not options.has_header,
            ),
            parse_options=arrow_csv.ParseOptions(
                delimiter=options.delimiter,
                quote_char=options.quote_character,
            ),
            convert_options=arrow_csv.ConvertOptions(strings_can_be_null=True),
        )
    except (pa.ArrowInvalid, pa.ArrowNotImplementedError) as exc:
        raise AdapterError(
            AdapterErrorCode.INVALID_CONFIGURATION,
            "The staged CSV could not be parsed with the approved options.",
            retryable=False,
        ) from exc
    if table.num_columns == 0:
        raise AdapterError(
            AdapterErrorCode.INVALID_CONFIGURATION,
            "The staged CSV has no columns.",
            retryable=False,
        )
    folded_names = [name.casefold() for name in table.column_names]
    if len(set(folded_names)) != len(folded_names):
        raise AdapterError(
            AdapterErrorCode.INVALID_CONFIGURATION,
            "The staged CSV has duplicate column names.",
            retryable=False,
        )
    return table.replace_schema_metadata(None)


def _columns(table: pa.Table) -> list[ColumnDefinition]:
    return [
        ColumnDefinition(
            name=field.name,
            logical_type=_logical_type(field.type),
            nullable=table.column(index).null_count > 0,
            ordinal=index,
        )
        for index, field in enumerate(table.schema)
    ]


def _model_bytes(model: SnapshotManifest) -> bytes:
    return (
        json.dumps(
            model.model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
        )
        + "\n"
    ).encode("utf-8")


class CsvSnapshotAdapter:
    name = "nunmai.csv"
    version = "1.0.0"
    source_kind = SourceKind.FILE

    def __init__(
        self,
        artifact_store: ArtifactStore,
        *,
        created_by: str = "svc_00000000-0000-4000-8000-000000000001",
        clock: Callable[[], datetime] = _utc_now,
        code_image_digest: str | None = None,
    ) -> None:
        self.artifact_store = artifact_store
        self.created_by = created_by
        self.clock = clock
        runtime = f"{self.name}:{self.version}|pyarrow:{pa.__version__}"
        self.code_image_digest = code_image_digest or (
            "sha256:" + hashlib.sha256(runtime.encode("utf-8")).hexdigest()
        )

    @staticmethod
    def _file_source(source: SourceDefinition) -> FileSource:
        if not isinstance(source, FileSource) or source.file_format != "csv":
            raise AdapterError(
                AdapterErrorCode.UNSUPPORTED,
                "This adapter supports staged CSV sources only.",
                retryable=False,
            )
        return source

    def _verified_content(self, source: FileSource) -> bytes:
        try:
            content = self.artifact_store.read_bytes(source.object_uri)
        except ArtifactStoreError as exc:
            raise AdapterError(
                AdapterErrorCode.NOT_FOUND,
                "The staged source artifact does not exist.",
                retryable=False,
            ) from exc
        if len(content) != source.byte_size or hashlib.sha256(content).hexdigest() != source.content_sha256:
            raise AdapterError(
                AdapterErrorCode.INVALID_CONFIGURATION,
                "The staged source artifact does not match its approved checksum and size.",
                retryable=False,
            )
        return content

    def test_connection(self, source: SourceDefinition) -> ConnectionTestResult:
        file_source = self._file_source(source)
        started = perf_counter()
        self._verified_content(file_source)
        return ConnectionTestResult(
            source_id=file_source.source_id,
            adapter_name=self.name,
            adapter_version=self.version,
            checked_at=self.clock(),
            latency_ms=max(0, round((perf_counter() - started) * 1000)),
        )

    def discover(self, source: SourceDefinition) -> DiscoveryResult:
        file_source = self._file_source(source)
        table = _read_csv(file_source, self._verified_content(file_source))
        return DiscoveryResult(
            source_id=file_source.source_id,
            adapter_name=self.name,
            adapter_version=self.version,
            discovered_at=self.clock(),
            assets=[
                DiscoveredAsset(
                    asset_id=idempotent_id("ast", file_source.source_id, "file"),
                    display_name=file_source.display_name,
                    locator=FileAssetLocator(object_uri=file_source.object_uri),
                    columns=_columns(table),
                    estimated_row_count=table.num_rows,
                    estimated_byte_size=file_source.byte_size,
                    supports_incremental=False,
                )
            ],
        )

    def create_snapshot(
        self,
        source: SourceDefinition,
        plan: SnapshotPlan,
    ) -> SnapshotManifest:
        file_source = self._file_source(source)
        if self.artifact_store.exists(plan.manifest_uri):
            existing = SnapshotManifest.model_validate_json(
                self.artifact_store.read_bytes(plan.manifest_uri)
            )
            return validate_snapshot_result(file_source, plan, existing)
        if len(plan.assets) != 1:
            raise AdapterError(
                AdapterErrorCode.UNSUPPORTED,
                "The CSV adapter requires exactly one file asset.",
                retryable=False,
            )

        table = _read_csv(file_source, self._verified_content(file_source))
        sink = pa.BufferOutputStream()
        parquet.write_table(
            table,
            sink,
            compression="zstd",
            use_dictionary=False,
            write_statistics=True,
            version="2.6",
            data_page_version="1.0",
        )
        parquet_content = sink.getvalue().to_pybytes()
        artifact_uri = f"{plan.assets[0].output_prefix}part-00000.parquet"
        stored = self.artifact_store.put_immutable(artifact_uri, parquet_content)
        manifest = SnapshotManifest(
            dataset_version_id=plan.dataset_version_id,
            run_id=plan.run_id,
            organization_id=plan.organization_id,
            project_id=plan.project_id,
            source_id=plan.source_id,
            request_fingerprint=plan.request_fingerprint,
            adapter=AdapterIdentity(
                name=self.name,
                version=self.version,
                engine_name="pyarrow",
                engine_version=pa.__version__,
            ),
            code_image_digest=self.code_image_digest,
            created_at=self.clock(),
            created_by=self.created_by,
            manifest_uri=plan.manifest_uri,
            total_row_count=table.num_rows,
            total_byte_size=stored.byte_size,
            assets=[
                SnapshotAssetManifest(
                    asset_id=plan.assets[0].asset_id,
                    locator=plan.assets[0].locator,
                    row_count=table.num_rows,
                    byte_size=stored.byte_size,
                    columns=_columns(table),
                    watermark=FileContentWatermark(
                        content_sha256=file_source.content_sha256
                    ),
                    artifacts=[
                        SnapshotArtifact(
                            uri=stored.uri,
                            byte_size=stored.byte_size,
                            sha256=stored.sha256,
                        )
                    ],
                )
            ],
        )
        validated = validate_snapshot_result(file_source, plan, manifest)
        self.artifact_store.put_immutable(plan.manifest_uri, _model_bytes(validated))
        return validated
