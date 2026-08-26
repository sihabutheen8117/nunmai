"""Immutable artifact-store boundary and zero-setup local implementation."""

from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
import hmac
import os
from pathlib import Path
from threading import RLock
from collections.abc import Callable
from enum import StrEnum
from typing import Protocol, runtime_checkable
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit, urlunsplit
from urllib.request import Request, urlopen
from uuid import uuid4


class ArtifactStoreError(ValueError):
    pass


class ArtifactConflictError(ArtifactStoreError):
    pass


class ArtifactDeleteOutcome(StrEnum):
    DELETED = "deleted"
    ALREADY_MISSING = "already_missing"
    FINGERPRINT_MISMATCH = "fingerprint_mismatch"


@dataclass(frozen=True, slots=True)
class StoredArtifact:
    uri: str
    byte_size: int
    sha256: str


@runtime_checkable
class ArtifactStore(Protocol):
    def exists(self, uri: str) -> bool: ...

    def read_bytes(self, uri: str) -> bytes: ...

    def put_immutable(self, uri: str, content: bytes) -> StoredArtifact: ...

    def delete_if_match(
        self, uri: str, expected_sha256: str
    ) -> ArtifactDeleteOutcome: ...


class LocalArtifactStore(ArtifactStore):
    """Map canonical `nunmai://tenants/...` URIs below one local root.

    Identical retries are accepted. A different payload at an existing URI is
    rejected, preserving the immutable-artifact contract.
    """

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = RLock()

    def _path(self, uri: str) -> Path:
        if "\\" in uri or "\x00" in uri:
            raise ArtifactStoreError("artifact URI contains unsupported characters")
        parsed = urlsplit(uri)
        if parsed.scheme != "nunmai" or parsed.netloc != "tenants":
            raise ArtifactStoreError("artifact URI must use nunmai://tenants")
        if parsed.query or parsed.fragment:
            raise ArtifactStoreError("artifact URI cannot contain query or fragment")
        segments = [segment for segment in parsed.path.split("/") if segment]
        if not segments or any(segment in {".", ".."} for segment in segments):
            raise ArtifactStoreError("artifact URI has an invalid path")
        candidate = self.root.joinpath(*segments).resolve()
        if candidate == self.root or self.root not in candidate.parents:
            raise ArtifactStoreError("artifact URI escapes the configured root")
        return candidate

    def exists(self, uri: str) -> bool:
        return self._path(uri).is_file()

    def read_bytes(self, uri: str) -> bytes:
        path = self._path(uri)
        try:
            return path.read_bytes()
        except FileNotFoundError as exc:
            raise ArtifactStoreError("artifact does not exist") from exc

    def put_immutable(self, uri: str, content: bytes) -> StoredArtifact:
        if not content:
            raise ArtifactStoreError("immutable artifacts cannot be empty")
        path = self._path(uri)
        digest = hashlib.sha256(content).hexdigest()
        with self._lock:
            if path.exists():
                existing = path.read_bytes()
                if existing != content:
                    raise ArtifactConflictError(
                        "immutable artifact URI already contains different content"
                    )
                return StoredArtifact(uri=uri, byte_size=len(existing), sha256=digest)

            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.parent / f".{path.name}.{uuid4().hex}.tmp"
            try:
                with temporary.open("xb") as stream:
                    stream.write(content)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
        return StoredArtifact(uri=uri, byte_size=len(content), sha256=digest)

    def delete_if_match(
        self, uri: str, expected_sha256: str
    ) -> ArtifactDeleteOutcome:
        path = self._path(uri)
        with self._lock:
            if not path.is_file():
                return ArtifactDeleteOutcome.ALREADY_MISSING
            if hashlib.sha256(path.read_bytes()).hexdigest() != expected_sha256:
                return ArtifactDeleteOutcome.FINGERPRINT_MISMATCH
            path.unlink()
            return ArtifactDeleteOutcome.DELETED


@dataclass(frozen=True, slots=True)
class S3Response:
    status: int
    headers: dict[str, str]
    body: bytes


S3Transport = Callable[[str, str, dict[str, str], bytes | None, float], S3Response]


def _urllib_s3_transport(
    method: str,
    url: str,
    headers: dict[str, str],
    body: bytes | None,
    timeout_seconds: float,
) -> S3Response:
    request = Request(url, data=body, headers=headers, method=method)
    try:
        with urlopen(request, timeout=timeout_seconds) as response:  # noqa: S310
            return S3Response(
                status=response.status,
                headers={key.casefold(): value for key, value in response.headers.items()},
                body=response.read(),
            )
    except HTTPError as exc:
        return S3Response(
            status=exc.code,
            headers={key.casefold(): value for key, value in exc.headers.items()},
            body=exc.read(4096),
        )
    except (URLError, OSError) as exc:
        raise ArtifactStoreError("object storage is unavailable") from exc


class S3ArtifactStore(ArtifactStore):
    """Minimal path-style S3 adapter with signed immutable conditional writes."""

    def __init__(
        self,
        *,
        endpoint: str,
        bucket: str,
        access_key_id: str,
        secret_access_key: str,
        region: str = "us-east-1",
        session_token: str | None = None,
        timeout_seconds: float = 15.0,
        transport: S3Transport = _urllib_s3_transport,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        parsed = urlsplit(endpoint)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
        ):
            raise ValueError("S3 endpoint is invalid")
        if not bucket or any(character not in "abcdefghijklmnopqrstuvwxyz0123456789.-" for character in bucket):
            raise ValueError("S3 bucket name is invalid")
        if not access_key_id or not secret_access_key or not region:
            raise ValueError("S3 credentials and region are required")
        self.endpoint = urlunsplit((parsed.scheme, parsed.netloc, "", "", ""))
        self.bucket = bucket
        self.access_key_id = access_key_id
        self.secret_access_key = secret_access_key
        self.region = region
        self.session_token = session_token
        self.timeout_seconds = timeout_seconds
        self.transport = transport
        self.clock = clock

    @staticmethod
    def _key(uri: str) -> str:
        if "\\" in uri or "\x00" in uri:
            raise ArtifactStoreError("artifact URI contains unsupported characters")
        parsed = urlsplit(uri)
        if parsed.scheme != "nunmai" or parsed.netloc != "tenants":
            raise ArtifactStoreError("artifact URI must use nunmai://tenants")
        if parsed.query or parsed.fragment:
            raise ArtifactStoreError("artifact URI cannot contain query or fragment")
        segments = [segment for segment in parsed.path.split("/") if segment]
        if not segments or any(segment in {".", ".."} for segment in segments):
            raise ArtifactStoreError("artifact URI has an invalid path")
        return "tenants/" + "/".join(segments)

    @staticmethod
    def _signing_key(secret: str, date: str, region: str) -> bytes:
        date_key = hmac.new(f"AWS4{secret}".encode(), date.encode(), hashlib.sha256).digest()
        region_key = hmac.new(date_key, region.encode(), hashlib.sha256).digest()
        service_key = hmac.new(region_key, b"s3", hashlib.sha256).digest()
        return hmac.new(service_key, b"aws4_request", hashlib.sha256).digest()

    def _request(
        self,
        method: str,
        uri: str,
        *,
        body: bytes | None = None,
        conditional_create: bool = False,
        match_etag: str | None = None,
    ) -> S3Response:
        key = self._key(uri)
        canonical_path = "/" + quote(f"{self.bucket}/{key}", safe="/-_.~")
        parsed_endpoint = urlsplit(self.endpoint)
        url = self.endpoint + canonical_path
        now = self.clock().astimezone(UTC)
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = now.strftime("%Y%m%d")
        payload = body or b""
        payload_hash = hashlib.sha256(payload).hexdigest()
        signing_headers = {
            "host": parsed_endpoint.netloc,
            "x-amz-content-sha256": payload_hash,
            "x-amz-date": amz_date,
        }
        if self.session_token is not None:
            signing_headers["x-amz-security-token"] = self.session_token
        if conditional_create:
            signing_headers["if-none-match"] = "*"
            signing_headers["x-amz-meta-sha256"] = payload_hash
        if match_etag is not None:
            signing_headers["if-match"] = match_etag
        signed_names = ";".join(sorted(signing_headers))
        canonical_headers = "".join(
            f"{name}:{signing_headers[name].strip()}\n"
            for name in sorted(signing_headers)
        )
        canonical_request = "\n".join(
            [
                method,
                canonical_path,
                "",
                canonical_headers,
                signed_names,
                payload_hash,
            ]
        )
        scope = f"{date_stamp}/{self.region}/s3/aws4_request"
        string_to_sign = "\n".join(
            [
                "AWS4-HMAC-SHA256",
                amz_date,
                scope,
                hashlib.sha256(canonical_request.encode()).hexdigest(),
            ]
        )
        signature = hmac.new(
            self._signing_key(self.secret_access_key, date_stamp, self.region),
            string_to_sign.encode(),
            hashlib.sha256,
        ).hexdigest()
        headers = {
            "Authorization": (
                f"AWS4-HMAC-SHA256 Credential={self.access_key_id}/{scope}, "
                f"SignedHeaders={signed_names}, Signature={signature}"
            ),
            "Host": parsed_endpoint.netloc,
            "X-Amz-Content-Sha256": payload_hash,
            "X-Amz-Date": amz_date,
        }
        if self.session_token is not None:
            headers["X-Amz-Security-Token"] = self.session_token
        if conditional_create:
            headers["If-None-Match"] = "*"
            headers["X-Amz-Meta-Sha256"] = payload_hash
        if match_etag is not None:
            headers["If-Match"] = match_etag
        return self.transport(method, url, headers, body, self.timeout_seconds)

    def exists(self, uri: str) -> bool:
        response = self._request("HEAD", uri)
        if response.status == 200:
            return True
        if response.status == 404:
            return False
        raise ArtifactStoreError("object storage existence check failed")

    def read_bytes(self, uri: str) -> bytes:
        response = self._request("GET", uri)
        if response.status == 404:
            raise ArtifactStoreError("artifact does not exist")
        if response.status != 200:
            raise ArtifactStoreError("object storage read failed")
        return response.body

    def put_immutable(self, uri: str, content: bytes) -> StoredArtifact:
        if not content:
            raise ArtifactStoreError("immutable artifacts cannot be empty")
        digest = hashlib.sha256(content).hexdigest()
        if self.exists(uri):
            existing = self.read_bytes(uri)
            if existing != content:
                raise ArtifactConflictError(
                    "immutable artifact URI already contains different content"
                )
            return StoredArtifact(uri=uri, byte_size=len(existing), sha256=digest)
        response = self._request(
            "PUT",
            uri,
            body=content,
            conditional_create=True,
        )
        if response.status in {200, 201, 204}:
            return StoredArtifact(uri=uri, byte_size=len(content), sha256=digest)
        if response.status in {409, 412}:
            existing = self.read_bytes(uri)
            if existing == content:
                return StoredArtifact(uri=uri, byte_size=len(existing), sha256=digest)
            raise ArtifactConflictError(
                "immutable artifact URI already contains different content"
            )
        raise ArtifactStoreError("object storage immutable write failed")

    def delete_if_match(
        self, uri: str, expected_sha256: str
    ) -> ArtifactDeleteOutcome:
        response = self._request("GET", uri)
        if response.status == 404:
            return ArtifactDeleteOutcome.ALREADY_MISSING
        if response.status != 200:
            raise ArtifactStoreError("object storage fingerprint check failed")
        if hashlib.sha256(response.body).hexdigest() != expected_sha256:
            return ArtifactDeleteOutcome.FINGERPRINT_MISMATCH
        etag = response.headers.get("etag")
        if not etag:
            raise ArtifactStoreError("object storage did not provide a deletion guard")
        deleted = self._request("DELETE", uri, match_etag=etag)
        if deleted.status in {200, 202, 204}:
            return ArtifactDeleteOutcome.DELETED
        if deleted.status == 404:
            return ArtifactDeleteOutcome.ALREADY_MISSING
        if deleted.status == 412:
            return ArtifactDeleteOutcome.FINGERPRINT_MISMATCH
        raise ArtifactStoreError("object storage exact deletion failed")
