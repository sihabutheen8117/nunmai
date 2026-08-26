"""Opt-in immutable-artifact smoke test against an S3-compatible endpoint."""

import os

import pytest

from nunmai_adapters.artifacts import ArtifactConflictError, S3ArtifactStore


@pytest.mark.integration
def test_s3_artifact_store_preserves_immutable_write_semantics() -> None:
    endpoint = os.getenv("NUNMAI_TEST_S3_ENDPOINT_URL", "").strip()
    if not endpoint:
        pytest.skip("Set NUNMAI_TEST_S3_ENDPOINT_URL to an isolated test endpoint")

    bucket = os.getenv("NUNMAI_TEST_S3_BUCKET", "").strip()
    access_key_id = os.getenv("NUNMAI_TEST_S3_ACCESS_KEY_ID", "")
    secret_access_key = os.getenv("NUNMAI_TEST_S3_SECRET_ACCESS_KEY", "")
    if not bucket or not access_key_id or not secret_access_key:
        pytest.fail("The test S3 bucket and credentials must be configured together")

    store = S3ArtifactStore(
        endpoint=endpoint,
        bucket=bucket,
        access_key_id=access_key_id,
        secret_access_key=secret_access_key,
        region=os.getenv("NUNMAI_TEST_S3_REGION", "us-east-1"),
        timeout_seconds=5,
    )
    uri = (
        "nunmai://tenants/org_11111111-1111-4111-8111-111111111111/"
        "projects/prj_22222222-2222-4222-8222-222222222222/"
        "integration/live-s3-v1.txt"
    )
    content = b"nunmai-live-s3-v1"

    first = store.put_immutable(uri, content)
    repeated = store.put_immutable(uri, content)

    assert repeated == first
    assert store.exists(uri) is True
    assert store.read_bytes(uri) == content
    with pytest.raises(ArtifactConflictError):
        store.put_immutable(uri, b"changed")
