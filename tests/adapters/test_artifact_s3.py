from datetime import UTC, datetime
import hashlib

import pytest

from nunmai_adapters.artifacts import (
    ArtifactDeleteOutcome,
    ArtifactConflictError,
    ArtifactStoreError,
    S3ArtifactStore,
    S3Response,
)


class FakeS3Transport:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.requests: list[tuple[str, str, dict[str, str]]] = []

    def __call__(self, method, url, headers, body, timeout_seconds):
        del timeout_seconds
        self.requests.append((method, url, headers))
        if method == "HEAD":
            return S3Response(200 if url in self.objects else 404, {}, b"")
        if method == "GET":
            if url not in self.objects:
                return S3Response(404, {}, b"")
            return S3Response(200, {"etag": '"fixture-etag"'}, self.objects[url])
        if method == "PUT":
            if url in self.objects:
                return S3Response(412, {}, b"")
            self.objects[url] = body or b""
            return S3Response(200, {}, b"")
        if method == "DELETE":
            if url not in self.objects:
                return S3Response(404, {}, b"")
            if headers.get("If-Match") != '"fixture-etag"':
                return S3Response(412, {}, b"")
            del self.objects[url]
            return S3Response(204, {}, b"")
        raise AssertionError(method)


def test_s3_store_signs_canonical_immutable_operations() -> None:
    transport = FakeS3Transport()
    store = S3ArtifactStore(
        endpoint="http://object-storage:8333",
        bucket="nunmai-artifacts",
        access_key_id="test-access",
        secret_access_key="test-secret",
        transport=transport,
        clock=lambda: datetime(2026, 8, 25, 10, 30, tzinfo=UTC),
    )
    uri = (
        "nunmai://tenants/org_11111111-1111-4111-8111-111111111111/"
        "projects/prj_22222222-2222-4222-8222-222222222222/input.csv"
    )

    first = store.put_immutable(uri, b"safe-content")
    repeated = store.put_immutable(uri, b"safe-content")

    assert first == repeated
    assert first.sha256 == hashlib.sha256(b"safe-content").hexdigest()
    assert store.exists(uri) is True
    assert store.read_bytes(uri) == b"safe-content"
    put = next(item for item in transport.requests if item[0] == "PUT")
    assert put[1].endswith(
        "/nunmai-artifacts/tenants/org_11111111-1111-4111-8111-111111111111/"
        "projects/prj_22222222-2222-4222-8222-222222222222/input.csv"
    )
    assert put[2]["If-None-Match"] == "*"
    assert put[2]["X-Amz-Meta-Sha256"] == first.sha256
    assert put[2]["Authorization"].startswith("AWS4-HMAC-SHA256 Credential=test-access/")
    assert "x-amz-meta-sha256" in put[2]["Authorization"]
    assert "test-secret" not in put[2]["Authorization"]

    assert store.delete_if_match(uri, "0" * 64) == (
        ArtifactDeleteOutcome.FINGERPRINT_MISMATCH
    )
    assert store.exists(uri) is True
    assert store.delete_if_match(uri, first.sha256) == ArtifactDeleteOutcome.DELETED
    delete = next(item for item in transport.requests if item[0] == "DELETE")
    assert delete[2]["If-Match"] == '"fixture-etag"'
    assert "if-match" in delete[2]["Authorization"]
    assert store.delete_if_match(uri, first.sha256) == (
        ArtifactDeleteOutcome.ALREADY_MISSING
    )

    with pytest.raises(ArtifactConflictError):
        store.put_immutable(uri, b"safe-content")
        store.put_immutable(uri, b"different")
    with pytest.raises(ArtifactStoreError):
        store.read_bytes(uri.replace("input.csv", "missing.csv"))
    with pytest.raises(ArtifactStoreError):
        store.exists("nunmai://tenants/../escape")


def test_s3_store_rejects_credentialed_endpoint() -> None:
    with pytest.raises(ValueError, match="endpoint"):
        S3ArtifactStore(
            endpoint="https://user:password@example.test",
            bucket="nunmai-artifacts",
            access_key_id="access",
            secret_access_key="secret",
        )
