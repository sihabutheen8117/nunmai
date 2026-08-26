from datetime import UTC, datetime
import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as parquet
import pytest

from nunmai_adapters.artifacts import (
    ArtifactConflictError,
    ArtifactStoreError,
    LocalArtifactStore,
)
from nunmai_api.csv_pipeline import CsvSnapshotProfileService
from nunmai_contracts.profile import SnapshotProfileResult


ORGANIZATION_ID = "org_11111111-1111-4111-8111-111111111111"
PROJECT_ID = "prj_22222222-2222-4222-8222-222222222222"
ACTOR_ID = "usr_33333333-3333-4333-8333-333333333333"
CSV = b"customer_id,spend,churned,segment\nA,10.5,false,smb\nB,20.0,true,smb\nC,,false,smb\n"


def execute(store: LocalArtifactStore, content: bytes = CSV) -> SnapshotProfileResult:
    return CsvSnapshotProfileService(store).execute(
        organization_id=ORGANIZATION_ID,
        project_id=PROJECT_ID,
        actor_id=ACTOR_ID,
        correlation_id="corr-csv-snapshot",
        idempotency_key="csv-snapshot-test-0001",
        display_name="customers.csv",
        content=content,
    )


def test_local_artifact_store_rejects_escape_and_conflicting_overwrite(tmp_path: Path) -> None:
    store = LocalArtifactStore(tmp_path)
    uri = f"nunmai://tenants/{ORGANIZATION_ID}/projects/{PROJECT_ID}/raw/value.bin"

    stored = store.put_immutable(uri, b"first")
    assert stored.sha256
    assert store.put_immutable(uri, b"first") == stored
    with pytest.raises(ArtifactConflictError):
        store.put_immutable(uri, b"second")
    with pytest.raises(ArtifactStoreError):
        store.put_immutable("nunmai://tenants/../escape", b"unsafe")


def test_csv_slice_publishes_real_parquet_manifest_and_row_value_free_profile(
    tmp_path: Path,
) -> None:
    store = LocalArtifactStore(tmp_path)
    result = execute(store)

    assert result.snapshot.total_row_count == 3
    assert result.profile.row_count == 3
    assert result.profile.column_count == 4
    artifact = result.snapshot.assets[0].artifacts[0]
    parquet_bytes = store.read_bytes(artifact.uri)
    assert parquet_bytes[:4] == b"PAR1"
    assert parquet_bytes[-4:] == b"PAR1"

    table = parquet.read_table(pa.BufferReader(parquet_bytes))
    assert table.column_names == ["customer_id", "spend", "churned", "segment"]
    assert table.num_rows == 3

    profiles = {column.name: column for column in result.profile.columns}
    assert profiles["spend"].null_count == 1
    assert profiles["spend"].minimum == 10.5
    assert profiles["spend"].maximum == 20.0
    assert profiles["segment"].constant is True
    profile_payload = store.read_bytes(result.profile.profile_uri)
    assert b'"smb"' not in profile_payload
    assert SnapshotProfileResult.model_validate(result.model_dump()) == result


def test_exact_retry_reuses_all_ids_and_immutable_evidence(tmp_path: Path) -> None:
    store = LocalArtifactStore(tmp_path)
    first = execute(store)
    second = execute(store)

    assert second == first
    with pytest.raises(ArtifactConflictError):
        execute(store, b"customer_id,churned\nDIFFERENT,true\n")
