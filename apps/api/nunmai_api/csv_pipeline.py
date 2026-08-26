"""Application service for the first CSV snapshot-and-profile vertical slice."""

from pathlib import PurePath
import re

from nunmai_adapters.artifacts import ArtifactStore
from nunmai_adapters.csv_snapshot import CsvSnapshotAdapter
from nunmai_adapters.profiling import TabularProfiler
from nunmai_contracts.identifiers import idempotent_id
from nunmai_contracts.profile import SnapshotProfileResult
from nunmai_contracts.source_snapshot import (
    CsvOptions,
    FileAssetLocator,
    FileFormat,
    FileSource,
    SnapshotAssetSelection,
    SnapshotRequest,
    compile_snapshot_plan,
)


IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9._:-]{16,200}$")
MAX_LOCAL_CSV_BYTES = 10_000_000


class CsvPipelineError(ValueError):
    pass


class CsvSnapshotProfileService:
    def __init__(self, artifact_store: ArtifactStore) -> None:
        self.artifact_store = artifact_store
        self.snapshot_adapter = CsvSnapshotAdapter(artifact_store)
        self.profiler = TabularProfiler(artifact_store)

    def execute(
        self,
        *,
        organization_id: str,
        project_id: str,
        actor_id: str,
        correlation_id: str,
        idempotency_key: str,
        display_name: str,
        content: bytes,
        delimiter: str = ",",
        quote_character: str = '"',
        has_header: bool = True,
    ) -> SnapshotProfileResult:
        if IDEMPOTENCY_KEY.fullmatch(idempotency_key) is None:
            raise CsvPipelineError("idempotency key has an unsupported format")
        if not content:
            raise CsvPipelineError("CSV content cannot be empty")
        if len(content) > MAX_LOCAL_CSV_BYTES:
            raise CsvPipelineError("CSV content exceeds the 10 MB local-slice limit")
        safe_name = PurePath(display_name.strip()).name
        if not safe_name or len(safe_name) > 120:
            raise CsvPipelineError("CSV display name must contain 1 to 120 characters")

        scope = (
            organization_id,
            project_id,
            "csv-snapshot-profile-v1",
            idempotency_key,
        )
        source_id = idempotent_id("src", *scope)
        dataset_version_id = idempotent_id("dsv", *scope)
        run_id = idempotent_id("run", *scope)
        profile_id = idempotent_id("pro", *scope)
        object_uri = (
            f"nunmai://tenants/{organization_id}/projects/{project_id}/"
            f"uploads/{source_id}/source.csv"
        )
        stored_source = self.artifact_store.put_immutable(object_uri, content)
        source = FileSource(
            source_id=source_id,
            organization_id=organization_id,
            project_id=project_id,
            display_name=safe_name,
            object_uri=object_uri,
            file_format=FileFormat.CSV,
            content_sha256=stored_source.sha256,
            byte_size=stored_source.byte_size,
            csv_options=CsvOptions(
                delimiter=delimiter,
                quote_character=quote_character,
                has_header=has_header,
            ),
        )
        discovery = self.snapshot_adapter.discover(source)
        request = SnapshotRequest(
            dataset_version_id=dataset_version_id,
            run_id=run_id,
            organization_id=organization_id,
            project_id=project_id,
            source=source,
            assets=[
                SnapshotAssetSelection(
                    asset_id=discovery.assets[0].asset_id,
                    locator=FileAssetLocator(object_uri=object_uri),
                )
            ],
            requested_by=actor_id,
            correlation_id=correlation_id,
            idempotency_key=idempotency_key,
        )
        snapshot = self.snapshot_adapter.create_snapshot(
            source,
            compile_snapshot_plan(request),
        )
        profile = self.profiler.create_profile(snapshot, profile_id)
        return SnapshotProfileResult(
            source=source,
            snapshot=snapshot,
            profile=profile,
        )
