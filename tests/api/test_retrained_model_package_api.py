from pathlib import Path

from fastapi.testclient import TestClient

from nunmai_api.artifact_dependencies import get_artifact_store
from nunmai_api.main import app
from nunmai_api.models import Project, ProjectStatus
from nunmai_api.packaging_dependencies import get_model_packager
from nunmai_api.repository import InMemoryRepository, get_repository
from nunmai_contracts.identifiers import idempotent_id
from tests.api.test_projects import headers
from tests.domain.test_model_package import FakeModelPackager
from tests.domain.test_retrained_model_package import retrained_package_inputs


client = TestClient(app)


def _repository_with_accepted_retrained_candidate(tmp_path: Path):
    store, prepared, incumbent, candidate, transition, model_bundle = (
        retrained_package_inputs(tmp_path)
    )
    repository = InMemoryRepository()
    repository._projects[candidate.organization_id][candidate.project_id] = Project(  # noqa: SLF001
        id=candidate.project_id,
        organization_id=candidate.organization_id,
        name="Retrained packaging test",
        description="",
        prediction_goal=None,
        status=ProjectStatus.ACTIVE,
        created_at=candidate.created_at,
        created_by=candidate.requested_by,
    )
    repository._prepared_datasets[candidate.organization_id][  # noqa: SLF001
        candidate.project_id
    ][prepared.preparation_run_id] = prepared
    repository._model_packages[candidate.organization_id][  # noqa: SLF001
        candidate.project_id
    ][incumbent.deployment_id] = incumbent
    repository._retraining_comparisons[candidate.organization_id][  # noqa: SLF001
        candidate.project_id
    ][candidate.comparison_id] = candidate.comparison
    repository._retrained_candidates[candidate.organization_id][  # noqa: SLF001
        candidate.project_id
    ][candidate.candidate_id] = candidate
    repository._retrained_candidate_by_comparison[candidate.organization_id][  # noqa: SLF001
        candidate.project_id
    ][candidate.comparison_id] = candidate.candidate_id
    repository._model_states[candidate.organization_id][  # noqa: SLF001
        candidate.project_id
    ][candidate.model_version_id] = transition.to_state
    repository._retrained_acceptance_transitions[candidate.organization_id][  # noqa: SLF001
        candidate.project_id
    ][candidate.model_version_id] = transition
    return repository, store, candidate, transition, model_bundle


def test_retrained_package_api_is_idempotent_scoped_and_non_promoting(
    tmp_path: Path,
) -> None:
    repository, store, candidate, transition, model_bundle = (
        _repository_with_accepted_retrained_candidate(tmp_path)
    )
    packager = FakeModelPackager()
    app.dependency_overrides[get_repository] = lambda: repository
    app.dependency_overrides[get_artifact_store] = lambda: store
    app.dependency_overrides[get_model_packager] = lambda: packager
    endpoint = (
        f"/v1/projects/{candidate.project_id}/retraining-comparisons/"
        f"{candidate.comparison_id}/candidate/package"
    )
    request_headers = {
        **headers(candidate.organization_id, "corr-retrained-package-api"),
        "Idempotency-Key": "retrained-package-api-0001",
    }

    first = client.post(endpoint, headers=request_headers)
    replayed = client.post(endpoint, headers=request_headers)
    alternate_key = client.post(
        endpoint,
        headers={
            **headers(candidate.organization_id, "corr-retrained-package-api"),
            "Idempotency-Key": "retrained-package-api-0002",
        },
    )
    listed = client.get(
        f"/v1/projects/{candidate.project_id}/retrained-model-packages",
        headers=headers(candidate.organization_id),
    )
    hidden = client.get(
        f"/v1/projects/{candidate.project_id}/retrained-model-packages",
        headers=headers("org_22222222-2222-4222-8222-222222222222"),
    )

    assert first.status_code == 201, first.text
    assert replayed.status_code == 201, replayed.text
    assert alternate_key.status_code == 201, alternate_key.text
    assert replayed.json() == first.json()
    assert alternate_key.json() == first.json()
    assert packager.calls == 1
    manifest = first.json()
    assert manifest["state"] == "package_validated"
    assert manifest["promotion_authorized"] is False
    assert manifest["champion_alias_changed"] is False
    assert manifest["production_traffic_authorized"] is False
    assert manifest["acceptance_transition"]["to_state"] == "accepted"
    assert store.read_bytes(manifest["source_model_clone"]["uri"]) == model_bundle
    assert listed.status_code == 200
    assert listed.json() == [manifest]
    assert hidden.status_code == 404
    events = repository.list_audit_events(candidate.organization_id)
    assert [item.action for item in events] == ["deployment.packaged"]
    assert events[0].previous_event_id == idempotent_id(
        "aud", transition.transition_id, "transitioned"
    )


def test_unaccepted_retrained_candidate_cannot_enter_packaging(tmp_path: Path) -> None:
    repository, store, candidate, _, _ = _repository_with_accepted_retrained_candidate(
        tmp_path
    )
    repository._model_states[candidate.organization_id][candidate.project_id][  # noqa: SLF001
        candidate.model_version_id
    ] = candidate.model_state
    repository._retrained_acceptance_transitions[candidate.organization_id][  # noqa: SLF001
        candidate.project_id
    ].clear()
    packager = FakeModelPackager()
    app.dependency_overrides[get_repository] = lambda: repository
    app.dependency_overrides[get_artifact_store] = lambda: store
    app.dependency_overrides[get_model_packager] = lambda: packager

    response = client.post(
        f"/v1/projects/{candidate.project_id}/retraining-comparisons/"
        f"{candidate.comparison_id}/candidate/package",
        headers={
            **headers(candidate.organization_id),
            "Idempotency-Key": "unaccepted-retrained-package-0001",
        },
    )

    assert response.status_code == 409
    assert packager.calls == 0
