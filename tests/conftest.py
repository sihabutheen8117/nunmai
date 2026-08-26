import pytest

from nunmai_adapters.artifacts import LocalArtifactStore
from nunmai_api.artifact_dependencies import get_artifact_store
from nunmai_api.main import app
from nunmai_api.repository import get_repository, repository


@pytest.fixture(autouse=True)
def clear_repository(tmp_path) -> None:
    repository.clear()
    app.dependency_overrides[get_repository] = lambda: repository
    app.dependency_overrides[get_artifact_store] = lambda: LocalArtifactStore(
        tmp_path / "artifacts"
    )
    yield
    app.dependency_overrides.clear()
