"""Environment-selected artifact-store dependency."""

from functools import lru_cache
import os

from nunmai_adapters.artifacts import ArtifactStore, LocalArtifactStore, S3ArtifactStore


@lru_cache(maxsize=8)
def _configured_artifact_store(
    root: str,
    endpoint: str,
    bucket: str,
    access_key_id: str,
    secret_access_key: str,
    region: str,
    session_token: str,
) -> ArtifactStore:
    if endpoint:
        return S3ArtifactStore(
            endpoint=endpoint,
            bucket=bucket,
            access_key_id=access_key_id,
            secret_access_key=secret_access_key,
            region=region,
            session_token=session_token or None,
        )
    return LocalArtifactStore(root)


def get_artifact_store() -> ArtifactStore:
    return _configured_artifact_store(
        os.getenv("NUNMAI_ARTIFACT_ROOT", ".runtime/artifacts").strip()
        or ".runtime/artifacts",
        os.getenv("NUNMAI_S3_ENDPOINT_URL", "").strip(),
        os.getenv("NUNMAI_S3_BUCKET", "nunmai-artifacts").strip(),
        os.getenv("NUNMAI_S3_ACCESS_KEY_ID", "")
        or os.getenv("AWS_ACCESS_KEY_ID", ""),
        os.getenv("NUNMAI_S3_SECRET_ACCESS_KEY", "")
        or os.getenv("AWS_SECRET_ACCESS_KEY", ""),
        os.getenv("AWS_DEFAULT_REGION", "us-east-1").strip() or "us-east-1",
        os.getenv("NUNMAI_S3_SESSION_TOKEN", "")
        or os.getenv("AWS_SESSION_TOKEN", ""),
    )
