from fastapi.testclient import TestClient

from nunmai_api.main import app
from nunmai_api.repository import InMemoryRepository, get_repository
from tests.api.test_projects import headers
from tests.domain.test_retraining_acceptance import (
    OPS,
    ORG,
    PROJECT,
    REVIEWER,
    passing_comparison,
)


client = TestClient(app)


def test_retrained_candidate_nomination_and_acceptance_are_separate_and_scoped() -> None:
    repository = InMemoryRepository()
    comparison = passing_comparison()
    repository._retraining_comparisons[ORG][PROJECT][  # noqa: SLF001
        comparison.comparison_id
    ] = comparison
    app.dependency_overrides[get_repository] = lambda: repository
    try:
        endpoint = (
            f"/v1/projects/{PROJECT}/retraining-comparisons/"
            f"{comparison.comparison_id}/candidate"
        )
        nomination_body = {
            "schema_version": "1.0.0",
            "actor_roles": ["operations_approver"],
            "rationale": (
                "Nominate this passing challenger for a separate ML acceptance review."
            ),
        }
        operations_headers = {
            **headers(ORG, "corr-retrained-candidate-api"),
            "X-Nunmai-Actor-ID": OPS,
            "Idempotency-Key": "retrained-candidate:api-0001",
        }
        nominated = client.post(
            endpoint,
            headers=operations_headers,
            json=nomination_body,
        )
        replayed = client.post(
            endpoint,
            headers=operations_headers,
            json=nomination_body,
        )
        assert nominated.status_code == 201, nominated.text
        assert replayed.status_code == 201, replayed.text
        assert replayed.json() == nominated.json()
        candidate = nominated.json()
        assert candidate["model_state"] == "candidate"
        assert candidate["comparison_id"] == comparison.comparison_id
        assert candidate["candidate_acceptance_authorized"] is False
        assert candidate["packaging_authorized"] is False
        assert candidate["promotion_authorized"] is False
        assert candidate["traffic_authorized"] is False

        acceptance_endpoint = f"{endpoint}/acceptance"
        pending = client.get(acceptance_endpoint, headers=operations_headers)
        assert pending.status_code == 200, pending.text
        assert pending.json()["evaluation"]["status"] == "pending"

        decision_body = {
            "schema_version": "1.0.0",
            "decision": "approve",
            "actor_roles": ["ml_reviewer"],
            "rationale": (
                "The retained shared-window evidence supports candidate acceptance."
            ),
        }
        self_decision = client.post(
            f"{acceptance_endpoint}/decisions",
            headers=operations_headers,
            json=decision_body,
        )
        assert self_decision.status_code == 403

        reviewer_headers = {
            **headers(ORG, "corr-retrained-candidate-review"),
            "X-Nunmai-Actor-ID": REVIEWER,
        }
        accepted = client.post(
            f"{acceptance_endpoint}/decisions",
            headers=reviewer_headers,
            json=decision_body,
        )
        replayed_decision = client.post(
            f"{acceptance_endpoint}/decisions",
            headers=reviewer_headers,
            json=decision_body,
        )
        assert accepted.status_code == 201, accepted.text
        assert replayed_decision.status_code == 201, replayed_decision.text
        assert accepted.json()["model_state"] == "accepted"
        assert accepted.json()["evaluation"]["status"] == "approved"
        assert accepted.json()["transition"]["comparison_id"] == comparison.comparison_id

        hidden = client.get(
            acceptance_endpoint,
            headers=headers("org_22222222-2222-4222-8222-222222222222"),
        )
        assert hidden.status_code == 404

        events = client.get("/v1/audit-events", headers=headers(ORG)).json()
        actions = [item["action"] for item in events]
        assert actions == [
            "model.registered",
            "model.nominated",
            "approval.requested",
            "approval.decided",
            "model.accepted",
        ]
        for previous, current in zip(events, events[1:]):
            assert current["previous_event_id"] == previous["id"]
    finally:
        app.dependency_overrides.pop(get_repository, None)
