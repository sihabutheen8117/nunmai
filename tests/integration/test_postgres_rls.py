"""Opt-in RLS smoke test against a migrated non-superuser PostgreSQL database."""

import os
from datetime import UTC, datetime, timedelta

import pytest

from nunmai_adapters.artifacts import LocalArtifactStore
from nunmai_api.csv_pipeline import CsvSnapshotProfileService
from nunmai_api.prediction_design_service import PredictionDesignPlanner
from nunmai_api.preparation_service import PreparedDatasetService
from nunmai_api.baseline_service import LogisticBaselineService
from nunmai_api.candidate_service import AutoGluonCandidateService
from nunmai_api.models import AuditEvent, Project, ProjectStatus
from nunmai_api.postgres_repository import PostgresRepository
from nunmai_contracts.identifiers import new_id
from nunmai_contracts.source_snapshot import contract_fingerprint
from nunmai_contracts.prediction_design import (
    PredictionDesignRequest,
    build_prediction_design_review,
)
from nunmai_contracts.governance import (
    ActorRole,
    ApprovalDecision,
    ApprovalDecisionKind,
    AuditAction,
    AuditOutcome,
    ResourceType,
    audit_payload_fingerprint,
)
from nunmai_contracts.candidate_acceptance import (
    create_candidate_acceptance_transition,
)
from tests.domain.test_candidate import FakeCandidateTrainer


@pytest.mark.integration
def test_postgres_rls_isolates_organizations(tmp_path) -> None:
    database_url = os.getenv("NUNMAI_TEST_DATABASE_URL", "").strip()
    if not database_url:
        pytest.skip("Set NUNMAI_TEST_DATABASE_URL to a migrated non-superuser test database")

    psycopg = pytest.importorskip("psycopg")
    first_org, second_org = new_id("org"), new_id("org")
    project_id, audit_id, snapshot_audit_id = new_id("prj"), new_id("aud"), new_id("aud")
    decision_audit_id: str | None = None
    preparation_audit_id: str | None = None
    baseline_audit_id: str | None = None
    candidate_audit_id: str | None = None
    candidate_decision_audit_id: str | None = None
    candidate_transition_audit_id: str | None = None
    now = datetime.now(UTC)

    with psycopg.connect(database_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
            if cursor.fetchone()[0]:
                pytest.skip("RLS verification requires a non-superuser database role")
            cursor.executemany(
                "INSERT INTO organizations (id, name) VALUES (%s, %s)",
                [(first_org, f"Test {first_org}"), (second_org, f"Test {second_org}")],
            )

    project = Project(
        id=project_id,
        organization_id=first_org,
        name="RLS smoke test",
        description="",
        prediction_goal=None,
        status=ProjectStatus.DRAFT,
        created_at=now,
        created_by="usr_88888888-8888-4888-8888-888888888888",
    )
    event = AuditEvent(
        id=audit_id,
        organization_id=first_org,
        actor_id="usr_88888888-8888-4888-8888-888888888888",
        action="project.created",
        resource_type="project",
        resource_id=project_id,
        resource_evidence_sha256=None,
        outcome="success",
        occurred_at=now,
        correlation_id="corr_integration",
        reason_code=None,
        policy_version=None,
        previous_event_id=None,
        payload_sha256=audit_payload_fingerprint(
            event_id=audit_id,
            organization_id=first_org,
            actor_id="usr_88888888-8888-4888-8888-888888888888",
            action=AuditAction.PROJECT_CREATED,
            resource_type=ResourceType.PROJECT,
            resource_id=project_id,
            resource_evidence_sha256=None,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=now,
            correlation_id="corr_integration",
        ),
    )
    repository = PostgresRepository(database_url)

    try:
        repository.create_project(project, event)
        assert [item.id for item in repository.list_projects(first_org)] == [project_id]
        assert repository.list_projects(second_org) == []
        assert [item.id for item in repository.list_audit_events(first_org)] == [audit_id]
        assert repository.list_audit_events(second_org) == []

        csv_rows = ["entity_id,amount,target"] + [
            f"E{index:03d},{index + 1},{'true' if index % 3 == 0 else 'false'}"
            for index in range(30)
        ]
        result = CsvSnapshotProfileService(LocalArtifactStore(tmp_path)).execute(
            organization_id=first_org,
            project_id=project_id,
            actor_id=project.created_by,
            correlation_id="corr_integration_snapshot",
            idempotency_key="integration-snapshot-0001",
            display_name="rls.csv",
            content=("\n".join(csv_rows) + "\n").encode(),
        )
        snapshot_evidence = contract_fingerprint(result.snapshot)
        snapshot_event = AuditEvent(
            id=snapshot_audit_id,
            organization_id=first_org,
            actor_id=project.created_by,
            action=AuditAction.SNAPSHOT_PUBLISHED,
            resource_type=ResourceType.DATASET_VERSION,
            resource_id=result.snapshot.dataset_version_id,
            resource_evidence_sha256=snapshot_evidence,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=result.profile.created_at,
            correlation_id="corr_integration_snapshot",
            reason_code=None,
            policy_version=None,
            previous_event_id=None,
            payload_sha256=audit_payload_fingerprint(
                event_id=snapshot_audit_id,
                organization_id=first_org,
                actor_id=project.created_by,
                action=AuditAction.SNAPSHOT_PUBLISHED,
                resource_type=ResourceType.DATASET_VERSION,
                resource_id=result.snapshot.dataset_version_id,
                resource_evidence_sha256=snapshot_evidence,
                outcome=AuditOutcome.SUCCESS,
                occurred_at=result.profile.created_at,
                correlation_id="corr_integration_snapshot",
            ),
        )
        repository.publish_snapshot_profile(
            result,
            snapshot_event,
            "integration-snapshot-0001",
        )
        assert repository.list_snapshot_profiles(first_org, project_id) == [result]
        assert repository.list_snapshot_profiles(second_org, project_id) == []

        proposal = PredictionDesignPlanner().propose(
            evidence=result,
            request=PredictionDesignRequest(
                dataset_version_id=result.snapshot.dataset_version_id,
                target="target",
                positive_class=True,
                entity_keys=["entity_id"],
                column_availability=[
                    {"column_name": "amount", "availability": "at_prediction"}
                ],
            ),
            requested_by=project.created_by,
            correlation_id="corr_integration_design",
            idempotency_key="integration-design-0001",
        )
        repository.publish_prediction_design(
            proposal,
            [],
            "integration-design-0001",
        )
        assert repository.list_prediction_designs(first_org, project_id) == [proposal]
        assert repository.list_prediction_designs(second_org, project_id) == []

        decided_at = proposal.approval_request.requested_at + timedelta(microseconds=1)
        decision = ApprovalDecision(
            decision_id=new_id("apd"),
            approval_id=proposal.approval_request.approval_id,
            organization_id=first_org,
            project_id=project_id,
            decision=ApprovalDecisionKind.APPROVE,
            decided_by="usr_77777777-7777-4777-8777-777777777777",
            actor_roles=[ActorRole.ML_REVIEWER],
            decided_at=decided_at,
            rationale="The integration prediction design evidence is acceptable.",
            request_fingerprint=proposal.approval_request_sha256,
            correlation_id="corr_integration_decision",
        )
        decision_evidence = contract_fingerprint(decision)
        decision_audit_id = new_id("aud")
        decision_event = AuditEvent(
            id=decision_audit_id,
            organization_id=first_org,
            actor_id=decision.decided_by,
            action=AuditAction.APPROVAL_DECIDED,
            resource_type=ResourceType.APPROVAL,
            resource_id=decision.approval_id,
            resource_evidence_sha256=decision_evidence,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=decided_at,
            correlation_id=decision.correlation_id,
            reason_code=None,
            policy_version=proposal.approval_request.policy.policy_version,
            previous_event_id=None,
            payload_sha256=audit_payload_fingerprint(
                event_id=decision_audit_id,
                organization_id=first_org,
                actor_id=decision.decided_by,
                action=AuditAction.APPROVAL_DECIDED,
                resource_type=ResourceType.APPROVAL,
                resource_id=decision.approval_id,
                resource_evidence_sha256=decision_evidence,
                outcome=AuditOutcome.SUCCESS,
                occurred_at=decided_at,
                correlation_id=decision.correlation_id,
                policy_version=proposal.approval_request.policy.policy_version,
            ),
        )
        repository.append_approval_decision(decision, decision_event)
        assert repository.list_approval_decisions(
            first_org,
            proposal.approval_request.approval_id,
        ) == [decision]
        assert repository.list_approval_decisions(
            second_org,
            proposal.approval_request.approval_id,
        ) == []

        review = build_prediction_design_review(proposal, [decision], decided_at)
        prepared = PreparedDatasetService(LocalArtifactStore(tmp_path)).execute(
            review=review,
            evidence=result,
            authorized_at=decided_at,
            idempotency_key="integration-preparation-0001",
        )
        prepared_evidence = contract_fingerprint(prepared)
        preparation_audit_id = new_id("aud")
        preparation_event = AuditEvent(
            id=preparation_audit_id,
            organization_id=first_org,
            actor_id=prepared.created_by,
            action=AuditAction.PREPARATION_COMPLETED,
            resource_type=ResourceType.RUN,
            resource_id=prepared.preparation_run_id,
            resource_evidence_sha256=prepared_evidence,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=prepared.created_at,
            correlation_id="corr_integration_preparation",
            reason_code=None,
            policy_version=PreparedDatasetService.version,
            previous_event_id=None,
            payload_sha256=audit_payload_fingerprint(
                event_id=preparation_audit_id,
                organization_id=first_org,
                actor_id=prepared.created_by,
                action=AuditAction.PREPARATION_COMPLETED,
                resource_type=ResourceType.RUN,
                resource_id=prepared.preparation_run_id,
                resource_evidence_sha256=prepared_evidence,
                outcome=AuditOutcome.SUCCESS,
                occurred_at=prepared.created_at,
                correlation_id="corr_integration_preparation",
                policy_version=PreparedDatasetService.version,
            ),
        )
        repository.publish_prepared_dataset(
            prepared,
            preparation_event,
            "integration-preparation-0001",
        )
        assert repository.list_prepared_datasets(first_org, project_id) == [prepared]
        assert repository.list_prepared_datasets(second_org, project_id) == []

        baseline = LogisticBaselineService(LocalArtifactStore(tmp_path)).execute(
            review=review,
            prepared=prepared,
            authorized_at=decided_at,
        )
        baseline_evidence = contract_fingerprint(baseline)
        baseline_audit_id = new_id("aud")
        baseline_event = AuditEvent(
            id=baseline_audit_id,
            organization_id=first_org,
            actor_id=baseline.created_by,
            action=AuditAction.MODEL_REGISTERED,
            resource_type=ResourceType.MODEL_VERSION,
            resource_id=baseline.model_version_id,
            resource_evidence_sha256=baseline_evidence,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=baseline.created_at,
            correlation_id="corr_integration_baseline",
            reason_code=None,
            policy_version=LogisticBaselineService.version,
            previous_event_id=preparation_audit_id,
            payload_sha256=audit_payload_fingerprint(
                event_id=baseline_audit_id,
                organization_id=first_org,
                actor_id=baseline.created_by,
                action=AuditAction.MODEL_REGISTERED,
                resource_type=ResourceType.MODEL_VERSION,
                resource_id=baseline.model_version_id,
                resource_evidence_sha256=baseline_evidence,
                outcome=AuditOutcome.SUCCESS,
                occurred_at=baseline.created_at,
                correlation_id="corr_integration_baseline",
                policy_version=LogisticBaselineService.version,
                previous_event_id=preparation_audit_id,
            ),
        )
        repository.publish_baseline_experiment(
            baseline,
            baseline_event,
            "integration-baseline-0001",
        )
        assert repository.list_baseline_experiments(first_org, project_id) == [baseline]
        assert repository.list_baseline_experiments(second_org, project_id) == []

        candidate = AutoGluonCandidateService(
            LocalArtifactStore(tmp_path),
            FakeCandidateTrainer(),
            clock=lambda: decided_at + timedelta(seconds=2),
        ).execute(
            review=review,
            prepared=prepared,
            baseline=baseline,
            authorized_at=decided_at,
            correlation_id="corr_integration_candidate",
        )
        candidate_evidence = contract_fingerprint(candidate)
        candidate_audit_id = new_id("aud")
        candidate_event = AuditEvent(
            id=candidate_audit_id,
            organization_id=first_org,
            actor_id=candidate.created_by,
            action=AuditAction.MODEL_REGISTERED,
            resource_type=ResourceType.MODEL_VERSION,
            resource_id=candidate.model_version_id,
            resource_evidence_sha256=candidate_evidence,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=candidate.created_at,
            correlation_id="corr_integration_candidate",
            reason_code=None,
            policy_version=AutoGluonCandidateService.version,
            previous_event_id=baseline_audit_id,
            payload_sha256=audit_payload_fingerprint(
                event_id=candidate_audit_id,
                organization_id=first_org,
                actor_id=candidate.created_by,
                action=AuditAction.MODEL_REGISTERED,
                resource_type=ResourceType.MODEL_VERSION,
                resource_id=candidate.model_version_id,
                resource_evidence_sha256=candidate_evidence,
                outcome=AuditOutcome.SUCCESS,
                occurred_at=candidate.created_at,
                correlation_id="corr_integration_candidate",
                policy_version=AutoGluonCandidateService.version,
                previous_event_id=baseline_audit_id,
            ),
        )
        repository.publish_candidate_experiment(
            candidate,
            [candidate_event],
            "integration-candidate-0001",
        )
        assert repository.get_candidate_experiment(
            first_org, project_id, candidate.experiment_id
        ) == candidate
        assert repository.get_candidate_experiment(
            second_org, project_id, candidate.experiment_id
        ) is None

        assert candidate.approval_request is not None
        assert candidate.approval_request_sha256 is not None
        candidate_decided_at = candidate.created_at + timedelta(microseconds=1)
        candidate_decision = ApprovalDecision(
            decision_id=new_id("apd"),
            approval_id=candidate.approval_request.approval_id,
            organization_id=first_org,
            project_id=project_id,
            decision=ApprovalDecisionKind.APPROVE,
            decided_by="usr_66666666-6666-4666-8666-666666666666",
            actor_roles=[ActorRole.ML_REVIEWER],
            decided_at=candidate_decided_at,
            rationale="The integration candidate evidence is acceptable for use.",
            request_fingerprint=candidate.approval_request_sha256,
            correlation_id="corr_integration_candidate_acceptance",
        )
        transition = create_candidate_acceptance_transition(
            transition_id=new_id("mst"),
            candidate=candidate,
            decisions=[candidate_decision],
            triggering_decision=candidate_decision,
        )
        candidate_decision_evidence = contract_fingerprint(candidate_decision)
        candidate_decision_audit_id = new_id("aud")
        candidate_decision_event = AuditEvent(
            id=candidate_decision_audit_id,
            organization_id=first_org,
            actor_id=candidate_decision.decided_by,
            action=AuditAction.APPROVAL_DECIDED,
            resource_type=ResourceType.APPROVAL,
            resource_id=candidate_decision.approval_id,
            resource_evidence_sha256=candidate_decision_evidence,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=candidate_decided_at,
            correlation_id=candidate_decision.correlation_id,
            reason_code=None,
            policy_version="candidate-acceptance-v1",
            previous_event_id=None,
            payload_sha256=audit_payload_fingerprint(
                event_id=candidate_decision_audit_id,
                organization_id=first_org,
                actor_id=candidate_decision.decided_by,
                action=AuditAction.APPROVAL_DECIDED,
                resource_type=ResourceType.APPROVAL,
                resource_id=candidate_decision.approval_id,
                resource_evidence_sha256=candidate_decision_evidence,
                outcome=AuditOutcome.SUCCESS,
                occurred_at=candidate_decided_at,
                correlation_id=candidate_decision.correlation_id,
                policy_version="candidate-acceptance-v1",
            ),
        )
        transition_evidence = contract_fingerprint(transition)
        candidate_transition_audit_id = new_id("aud")
        transition_event = AuditEvent(
            id=candidate_transition_audit_id,
            organization_id=first_org,
            actor_id=candidate_decision.decided_by,
            action=AuditAction.MODEL_ACCEPTED,
            resource_type=ResourceType.MODEL_VERSION,
            resource_id=candidate.model_version_id,
            resource_evidence_sha256=transition_evidence,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=candidate_decided_at,
            correlation_id=candidate_decision.correlation_id,
            reason_code=None,
            policy_version="candidate-acceptance-v1",
            previous_event_id=candidate_decision_audit_id,
            payload_sha256=audit_payload_fingerprint(
                event_id=candidate_transition_audit_id,
                organization_id=first_org,
                actor_id=candidate_decision.decided_by,
                action=AuditAction.MODEL_ACCEPTED,
                resource_type=ResourceType.MODEL_VERSION,
                resource_id=candidate.model_version_id,
                resource_evidence_sha256=transition_evidence,
                outcome=AuditOutcome.SUCCESS,
                occurred_at=candidate_decided_at,
                correlation_id=candidate_decision.correlation_id,
                policy_version="candidate-acceptance-v1",
                previous_event_id=candidate_decision_audit_id,
            ),
        )
        repository.append_candidate_acceptance_decision(
            candidate_decision,
            candidate_decision_event,
            transition,
            transition_event,
        )
        assert repository.get_model_version_state(
            first_org, project_id, candidate.model_version_id
        ).value == "accepted"
        assert repository.get_model_version_state(
            second_org, project_id, candidate.model_version_id
        ) is None
        assert repository.get_candidate_acceptance_transition(
            first_org, project_id, candidate.model_version_id
        ) == transition
        assert repository.get_candidate_acceptance_transition(
            second_org, project_id, candidate.model_version_id
        ) is None
    finally:
        admin_database_url = os.getenv("NUNMAI_TEST_ADMIN_DATABASE_URL", "").strip()
        if admin_database_url:
            with psycopg.connect(admin_database_url) as connection:
                with connection.cursor() as cursor:
                    cursor.execute(
                        "DELETE FROM audit_events WHERE organization_id = %s",
                        (first_org,),
                    )
                    cursor.execute(
                        "DELETE FROM batch_prediction_jobs WHERE project_id = %s",
                        (project_id,),
                    )
                    cursor.execute(
                        "DELETE FROM model_packages WHERE project_id = %s",
                        (project_id,),
                    )
                    cursor.execute(
                        "DELETE FROM candidate_acceptance_transitions WHERE project_id = %s",
                        (project_id,),
                    )
                    cursor.execute(
                        "DELETE FROM candidate_experiments WHERE project_id = %s",
                        (project_id,),
                    )
                    cursor.execute(
                        "DELETE FROM baseline_experiments WHERE project_id = %s",
                        (project_id,),
                    )
                    cursor.execute(
                        "DELETE FROM model_versions WHERE project_id = %s",
                        (project_id,),
                    )
                    cursor.execute(
                        "DELETE FROM prepared_datasets WHERE project_id = %s",
                        (project_id,),
                    )
                    cursor.execute(
                        "DELETE FROM prediction_designs WHERE project_id = %s",
                        (project_id,),
                    )
                    cursor.execute(
                        "DELETE FROM approval_decisions WHERE project_id = %s",
                        (project_id,),
                    )
                    cursor.execute(
                        "DELETE FROM approval_requests WHERE project_id = %s",
                        (project_id,),
                    )
                    cursor.execute(
                        "DELETE FROM snapshot_profiles WHERE project_id = %s",
                        (project_id,),
                    )
                    cursor.execute("DELETE FROM projects WHERE id = %s", (project_id,))
                    cursor.execute(
                        "DELETE FROM organizations WHERE id IN (%s, %s)",
                        (first_org, second_org),
                    )
