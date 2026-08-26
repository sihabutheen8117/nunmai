from contextlib import AbstractContextManager
from datetime import UTC, datetime
from typing import Any
from pathlib import Path

import pytest

from nunmai_api.models import AuditEvent, Project, ProjectStatus
from nunmai_api.csv_pipeline import CsvSnapshotProfileService
from nunmai_api.prediction_design_service import PredictionDesignPlanner
from nunmai_api.preparation_service import PreparedDatasetService
from nunmai_api.baseline_service import LogisticBaselineService
from nunmai_api.candidate_service import AutoGluonCandidateService
from nunmai_api.model_package_service import BentoMLModelPackageService
from nunmai_api.retrained_model_package_service import (
    RetrainedBentoMLModelPackageService,
)
from nunmai_api.batch_prediction_service import BatchPredictionService
from nunmai_api.batch_execution_service import BatchExecutionCoordinator
from nunmai_adapters.artifacts import LocalArtifactStore
from nunmai_adapters.orchestration import InlineBatchOrchestrator
from nunmai_api.postgres_repository import PostgresRepository
from nunmai_api.repository import DuplicateProjectNameError, OrganizationNotFoundError
from nunmai_contracts.governance import (
    ActorRole,
    ApprovalDecision,
    ApprovalDecisionKind,
    AuditAction,
    AuditOutcome,
    ModelVersionState,
    ResourceType,
    audit_payload_fingerprint,
)
from nunmai_contracts.candidate_acceptance import (
    create_candidate_acceptance_transition,
)
from nunmai_contracts.prediction_design import PredictionDesignRequest
from nunmai_contracts.source_snapshot import contract_fingerprint
from nunmai_contracts.batch_execution import BatchExecutionState
from tests.domain.test_preparation import approved_inputs
from tests.domain.test_baseline import baseline_inputs
from tests.domain.test_candidate import FakeCandidateTrainer
from tests.domain.test_candidate_acceptance import (
    nominated_candidate,
    reviewer_decision,
)
from tests.domain.test_model_package import accepted_package_inputs, FakeModelPackager
from tests.domain.test_retrained_model_package import retrained_package_inputs
from tests.domain.test_batch_prediction import FakeBatchPredictionRuntime, batch_csv


class FakeDatabaseError(Exception):
    def __init__(self, sqlstate: str) -> None:
        self.sqlstate = sqlstate


class FakeCursor:
    def __init__(
        self,
        rows: list[dict[str, Any]] | None = None,
        fail_on_statement: int | None = None,
        sqlstate: str = "23505",
    ) -> None:
        self.rows = rows or []
        self.fail_on_statement = fail_on_statement
        self.sqlstate = sqlstate
        self.statements: list[tuple[str, object]] = []

    def __enter__(self) -> "FakeCursor":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def execute(self, query: str, params: object = None) -> None:
        self.statements.append((" ".join(query.split()), params))
        if self.fail_on_statement == len(self.statements):
            raise FakeDatabaseError(self.sqlstate)

    def fetchall(self) -> list[dict[str, Any]]:
        return self.rows


class SequencedCursor(FakeCursor):
    def __init__(self, row_batches: list[list[dict[str, Any]]]) -> None:
        super().__init__()
        self.row_batches = list(row_batches)

    def fetchall(self) -> list[dict[str, Any]]:
        if not self.row_batches:
            raise AssertionError("No configured database result remains")
        return self.row_batches.pop(0)


class FakeConnection(AbstractContextManager["FakeConnection"]):
    def __init__(self, cursor: FakeCursor) -> None:
        self._cursor = cursor
        self.exit_exception: type[BaseException] | None = None

    def __enter__(self) -> "FakeConnection":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: object,
    ) -> None:
        self.exit_exception = exc_type
        return None

    def cursor(self) -> FakeCursor:
        return self._cursor


def project_and_event() -> tuple[Project, AuditEvent]:
    now = datetime.now(UTC)
    project = Project(
        id="prj_11111111-1111-4111-8111-111111111111",
        organization_id="org_22222222-2222-4222-8222-222222222222",
        name="Churn",
        description="",
        prediction_goal=None,
        status=ProjectStatus.DRAFT,
        created_at=now,
        created_by="usr_88888888-8888-4888-8888-888888888888",
    )
    event_id = "aud_33333333-3333-4333-8333-333333333333"
    event = AuditEvent(
        id=event_id,
        organization_id=project.organization_id,
        actor_id="usr_88888888-8888-4888-8888-888888888888",
        action="project.created",
        resource_type="project",
        resource_id=project.id,
        resource_evidence_sha256=None,
        outcome="success",
        occurred_at=now,
        correlation_id="corr_test",
        reason_code=None,
        policy_version=None,
        previous_event_id=None,
        payload_sha256=audit_payload_fingerprint(
            event_id=event_id,
            organization_id=project.organization_id,
            actor_id="usr_88888888-8888-4888-8888-888888888888",
            action=AuditAction.PROJECT_CREATED,
            resource_type=ResourceType.PROJECT,
            resource_id=project.id,
            resource_evidence_sha256=None,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=now,
            correlation_id="corr_test",
        ),
    )
    return project, event


def repository_with(cursor: FakeCursor) -> tuple[PostgresRepository, FakeConnection]:
    connection = FakeConnection(cursor)
    repository = PostgresRepository(
        "",
        connection_factory=lambda: connection,
    )
    return repository, connection


def test_create_sets_local_tenant_before_atomic_project_and_audit_writes() -> None:
    cursor = FakeCursor()
    repository, connection = repository_with(cursor)
    project, event = project_and_event()

    assert repository.create_project(project, event) == project

    assert "set_config('app.current_organization_id', %s, true)" in cursor.statements[0][0]
    assert cursor.statements[0][1] == (project.organization_id,)
    assert "INSERT INTO projects" in cursor.statements[1][0]
    assert "INSERT INTO audit_events" in cursor.statements[2][0]
    assert connection.exit_exception is None


def test_read_sets_tenant_before_select() -> None:
    project, _ = project_and_event()
    cursor = FakeCursor(rows=[project.model_dump()])
    repository, _ = repository_with(cursor)

    assert repository.list_projects(project.organization_id) == [project]
    assert "set_config" in cursor.statements[0][0]
    assert "FROM projects" in cursor.statements[1][0]


@pytest.mark.parametrize(
    ("sqlstate", "expected_exception"),
    [
        ("23505", DuplicateProjectNameError),
        ("23503", OrganizationNotFoundError),
    ],
)
def test_create_maps_database_constraint_errors(
    sqlstate: str,
    expected_exception: type[ValueError],
) -> None:
    cursor = FakeCursor(fail_on_statement=2, sqlstate=sqlstate)
    repository, connection = repository_with(cursor)
    project, event = project_and_event()

    with pytest.raises(expected_exception):
        repository.create_project(project, event)

    assert connection.exit_exception is FakeDatabaseError


def test_snapshot_profile_publish_sets_tenant_and_writes_evidence_atomically(
    tmp_path: Path,
) -> None:
    project, _ = project_and_event()
    result = CsvSnapshotProfileService(LocalArtifactStore(tmp_path)).execute(
        organization_id=project.organization_id,
        project_id=project.id,
        actor_id=project.created_by,
        correlation_id="corr_snapshot_repo",
        idempotency_key="snapshot-repository-0001",
        display_name="customers.csv",
        content=b"customer_id,target\nA,false\nB,true\n",
    )
    now = result.profile.created_at
    event_id = "aud_44444444-4444-4444-8444-444444444444"
    event = AuditEvent(
        id=event_id,
        organization_id=project.organization_id,
        actor_id=project.created_by,
        action=AuditAction.SNAPSHOT_PUBLISHED,
        resource_type=ResourceType.DATASET_VERSION,
        resource_id=result.snapshot.dataset_version_id,
        resource_evidence_sha256=result.profile.snapshot_manifest_sha256,
        outcome=AuditOutcome.SUCCESS,
        occurred_at=now,
        correlation_id="corr_snapshot_repo",
        reason_code=None,
        policy_version=None,
        previous_event_id=None,
        payload_sha256=audit_payload_fingerprint(
            event_id=event_id,
            organization_id=project.organization_id,
            actor_id=project.created_by,
            action=AuditAction.SNAPSHOT_PUBLISHED,
            resource_type=ResourceType.DATASET_VERSION,
            resource_id=result.snapshot.dataset_version_id,
            resource_evidence_sha256=result.profile.snapshot_manifest_sha256,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=now,
            correlation_id="corr_snapshot_repo",
        ),
    )
    cursor = FakeCursor()
    repository, connection = repository_with(cursor)

    assert repository.publish_snapshot_profile(
        result,
        event,
        "snapshot-repository-0001",
    ) == result

    assert "set_config" in cursor.statements[0][0]
    assert "INSERT INTO snapshot_profiles" in cursor.statements[1][0]
    assert "INSERT INTO audit_events" in cursor.statements[2][0]
    assert connection.exit_exception is None


def test_prediction_design_publish_writes_approval_plan_and_audit_in_one_transaction(
    tmp_path: Path,
) -> None:
    project, event = project_and_event()
    rows = ["entity_id,amount,target"] + [
        f"E{index:03d},{index + 1},{'true' if index % 3 == 0 else 'false'}"
        for index in range(30)
    ]
    evidence = CsvSnapshotProfileService(LocalArtifactStore(tmp_path)).execute(
        organization_id=project.organization_id,
        project_id=project.id,
        actor_id=project.created_by,
        correlation_id="corr_design_repo",
        idempotency_key="design-repository-evidence-0001",
        display_name="design.csv",
        content=("\n".join(rows) + "\n").encode(),
    )
    proposal = PredictionDesignPlanner().propose(
        evidence=evidence,
        request=PredictionDesignRequest(
            dataset_version_id=evidence.snapshot.dataset_version_id,
            target="target",
            positive_class=True,
            entity_keys=["entity_id"],
            column_availability=[
                {"column_name": "amount", "availability": "at_prediction"}
            ],
        ),
        requested_by=project.created_by,
        correlation_id="corr_design_repo",
        idempotency_key="prediction-design-repository-0001",
    )
    cursor = FakeCursor()
    repository, connection = repository_with(cursor)

    assert repository.publish_prediction_design(
        proposal,
        [event],
        "prediction-design-repository-0001",
    ) == proposal

    assert "set_config" in cursor.statements[0][0]
    assert "INSERT INTO approval_requests" in cursor.statements[1][0]
    assert "INSERT INTO prediction_designs" in cursor.statements[2][0]
    assert "INSERT INTO audit_events" in cursor.statements[3][0]
    assert connection.exit_exception is None

    cursor.rows = [{"proposal": proposal.model_dump(mode="json")}]
    assert repository.get_prediction_design(
        project.organization_id,
        project.id,
        proposal.plan.plan_id,
    ) == proposal
    assert "FROM prediction_designs" in cursor.statements[5][0]


def test_approval_decision_append_sets_tenant_and_audits_atomically() -> None:
    project, _ = project_and_event()
    now = datetime.now(UTC)
    decision = ApprovalDecision(
        decision_id="apd_44444444-4444-4444-8444-444444444444",
        approval_id="apr_55555555-5555-4555-8555-555555555555",
        organization_id=project.organization_id,
        project_id=project.id,
        decision=ApprovalDecisionKind.APPROVE,
        decided_by="usr_66666666-6666-4666-8666-666666666666",
        actor_roles=[ActorRole.ML_REVIEWER],
        decided_at=now,
        rationale="The prediction design evidence has been reviewed.",
        request_fingerprint="a" * 64,
        correlation_id="corr_decision_repo",
    )
    evidence = contract_fingerprint(decision)
    event_id = "aud_77777777-7777-4777-8777-777777777777"
    event = AuditEvent(
        id=event_id,
        organization_id=project.organization_id,
        actor_id=decision.decided_by,
        action=AuditAction.APPROVAL_DECIDED,
        resource_type=ResourceType.APPROVAL,
        resource_id=decision.approval_id,
        resource_evidence_sha256=evidence,
        outcome=AuditOutcome.SUCCESS,
        occurred_at=now,
        correlation_id=decision.correlation_id,
        reason_code=None,
        policy_version="prediction-design-v1",
        previous_event_id=None,
        payload_sha256=audit_payload_fingerprint(
            event_id=event_id,
            organization_id=project.organization_id,
            actor_id=decision.decided_by,
            action=AuditAction.APPROVAL_DECIDED,
            resource_type=ResourceType.APPROVAL,
            resource_id=decision.approval_id,
            resource_evidence_sha256=evidence,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=now,
            correlation_id=decision.correlation_id,
            policy_version="prediction-design-v1",
        ),
    )
    cursor = FakeCursor()
    repository, connection = repository_with(cursor)

    assert repository.append_approval_decision(decision, event) == decision
    assert "set_config" in cursor.statements[0][0]
    assert "INSERT INTO approval_decisions" in cursor.statements[1][0]
    assert "INSERT INTO audit_events" in cursor.statements[2][0]
    assert connection.exit_exception is None


def test_approval_decision_reads_are_tenant_scoped() -> None:
    project, _ = project_and_event()
    row = {
        "decision_id": "apd_44444444-4444-4444-8444-444444444444",
        "approval_id": "apr_55555555-5555-4555-8555-555555555555",
        "organization_id": project.organization_id,
        "project_id": project.id,
        "decision": "approve",
        "decided_by": "usr_66666666-6666-4666-8666-666666666666",
        "actor_roles": ["ml_reviewer"],
        "decided_at": datetime.now(UTC),
        "rationale": "The prediction design evidence has been reviewed.",
        "request_fingerprint": "a" * 64,
        "correlation_id": "corr_decision_repo",
        "schema_version": "1.0.0",
    }
    cursor = FakeCursor(rows=[row])
    repository, _ = repository_with(cursor)

    decisions = repository.list_approval_decisions(
        project.organization_id,
        row["approval_id"],
    )
    assert decisions == [ApprovalDecision.model_validate(row)]
    assert "set_config" in cursor.statements[0][0]
    assert "FROM approval_decisions" in cursor.statements[1][0]

    found = repository.get_approval_decision_by_actor(
        project.organization_id,
        row["approval_id"],
        row["decided_by"],
    )
    assert found == ApprovalDecision.model_validate(row)
    assert "FROM approval_decisions" in cursor.statements[3][0]


def test_prepared_dataset_publish_and_reads_are_tenant_scoped_and_atomic(
    tmp_path: Path,
) -> None:
    snapshot_profile, _, review, decided_at = approved_inputs(tmp_path)
    manifest = PreparedDatasetService(LocalArtifactStore(tmp_path)).execute(
        review=review,
        evidence=snapshot_profile,
        authorized_at=decided_at,
        idempotency_key="prepared-dataset-repository-0001",
    )
    evidence = contract_fingerprint(manifest)
    event_id = "aud_99999999-9999-4999-8999-999999999999"
    event = AuditEvent(
        id=event_id,
        organization_id=manifest.organization_id,
        actor_id=manifest.created_by,
        action=AuditAction.PREPARATION_COMPLETED,
        resource_type=ResourceType.RUN,
        resource_id=manifest.preparation_run_id,
        resource_evidence_sha256=evidence,
        outcome=AuditOutcome.SUCCESS,
        occurred_at=manifest.created_at,
        correlation_id="corr_prepared_repo",
        reason_code=None,
        policy_version=PreparedDatasetService.version,
        previous_event_id=None,
        payload_sha256=audit_payload_fingerprint(
            event_id=event_id,
            organization_id=manifest.organization_id,
            actor_id=manifest.created_by,
            action=AuditAction.PREPARATION_COMPLETED,
            resource_type=ResourceType.RUN,
            resource_id=manifest.preparation_run_id,
            resource_evidence_sha256=evidence,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=manifest.created_at,
            correlation_id="corr_prepared_repo",
            policy_version=PreparedDatasetService.version,
        ),
    )
    cursor = FakeCursor()
    repository, connection = repository_with(cursor)

    assert repository.publish_prepared_dataset(
        manifest,
        event,
        "prepared-dataset-repository-0001",
    ) == manifest
    assert "set_config" in cursor.statements[0][0]
    assert "INSERT INTO prepared_datasets" in cursor.statements[1][0]
    assert "INSERT INTO audit_events" in cursor.statements[2][0]
    assert connection.exit_exception is None

    cursor.rows = [{"manifest": manifest.model_dump(mode="json")}]
    assert repository.get_prepared_dataset_by_key(
        manifest.organization_id,
        manifest.project_id,
        "prepared-dataset-repository-0001",
    ) == manifest
    assert "FROM prepared_datasets" in cursor.statements[4][0]
    assert repository.list_prepared_datasets(
        manifest.organization_id,
        manifest.project_id,
    ) == [manifest]
    assert "FROM prepared_datasets" in cursor.statements[6][0]


def test_baseline_publish_registers_model_and_reads_are_tenant_scoped_and_atomic(
    tmp_path: Path,
) -> None:
    store, _, review, prepared, decided_at = baseline_inputs(tmp_path)
    manifest = LogisticBaselineService(store).execute(
        review=review,
        prepared=prepared,
        authorized_at=decided_at,
    )
    evidence = contract_fingerprint(manifest)
    event_id = "aud_aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    event = AuditEvent(
        id=event_id,
        organization_id=manifest.organization_id,
        actor_id=manifest.created_by,
        action=AuditAction.MODEL_REGISTERED,
        resource_type=ResourceType.MODEL_VERSION,
        resource_id=manifest.model_version_id,
        resource_evidence_sha256=evidence,
        outcome=AuditOutcome.SUCCESS,
        occurred_at=manifest.created_at,
        correlation_id="corr_baseline_repo",
        reason_code=None,
        policy_version=LogisticBaselineService.version,
        previous_event_id=None,
        payload_sha256=audit_payload_fingerprint(
            event_id=event_id,
            organization_id=manifest.organization_id,
            actor_id=manifest.created_by,
            action=AuditAction.MODEL_REGISTERED,
            resource_type=ResourceType.MODEL_VERSION,
            resource_id=manifest.model_version_id,
            resource_evidence_sha256=evidence,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=manifest.created_at,
            correlation_id="corr_baseline_repo",
            policy_version=LogisticBaselineService.version,
        ),
    )
    cursor = FakeCursor()
    repository, connection = repository_with(cursor)

    assert repository.publish_baseline_experiment(
        manifest,
        event,
        "baseline-repository-0001",
    ) == manifest
    assert "set_config" in cursor.statements[0][0]
    assert "INSERT INTO model_versions" in cursor.statements[1][0]
    assert "INSERT INTO baseline_experiments" in cursor.statements[2][0]
    assert "INSERT INTO audit_events" in cursor.statements[3][0]
    assert connection.exit_exception is None

    cursor.rows = [{"manifest": prepared.model_dump(mode="json")}]
    assert repository.get_prepared_dataset(
        manifest.organization_id,
        manifest.project_id,
        manifest.preparation_run_id,
    ) == prepared
    assert "FROM prepared_datasets" in cursor.statements[5][0]

    cursor.rows = [{"manifest": manifest.model_dump(mode="json")}]
    assert repository.get_baseline_by_preparation(
        manifest.organization_id,
        manifest.project_id,
        manifest.preparation_run_id,
    ) == manifest
    assert "FROM baseline_experiments" in cursor.statements[7][0]
    assert repository.list_baseline_experiments(
        manifest.organization_id,
        manifest.project_id,
    ) == [manifest]
    assert "FROM baseline_experiments" in cursor.statements[9][0]


def test_candidate_publish_registers_model_approval_and_immutable_evidence(
    tmp_path: Path,
) -> None:
    store, _, review, prepared, decided_at = baseline_inputs(tmp_path)
    baseline = LogisticBaselineService(store).execute(
        review=review,
        prepared=prepared,
        authorized_at=decided_at,
    )
    manifest = AutoGluonCandidateService(store, FakeCandidateTrainer()).execute(
        review=review,
        prepared=prepared,
        baseline=baseline,
        authorized_at=decided_at,
        correlation_id="corr_candidate_repo",
    )
    evidence = contract_fingerprint(manifest)
    event_id = "aud_bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    event = AuditEvent(
        id=event_id,
        organization_id=manifest.organization_id,
        actor_id=manifest.created_by,
        action=AuditAction.MODEL_REGISTERED,
        resource_type=ResourceType.MODEL_VERSION,
        resource_id=manifest.model_version_id,
        resource_evidence_sha256=evidence,
        outcome=AuditOutcome.SUCCESS,
        occurred_at=manifest.created_at,
        correlation_id="corr_candidate_repo",
        reason_code=None,
        policy_version=AutoGluonCandidateService.version,
        previous_event_id=None,
        payload_sha256=audit_payload_fingerprint(
            event_id=event_id,
            organization_id=manifest.organization_id,
            actor_id=manifest.created_by,
            action=AuditAction.MODEL_REGISTERED,
            resource_type=ResourceType.MODEL_VERSION,
            resource_id=manifest.model_version_id,
            resource_evidence_sha256=evidence,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=manifest.created_at,
            correlation_id="corr_candidate_repo",
            policy_version=AutoGluonCandidateService.version,
        ),
    )
    cursor = FakeCursor()
    repository, connection = repository_with(cursor)

    assert repository.publish_candidate_experiment(
        manifest,
        [event],
        "candidate-repository-0001",
    ) == manifest
    assert "set_config" in cursor.statements[0][0]
    assert "INSERT INTO model_versions" in cursor.statements[1][0]
    assert "INSERT INTO approval_requests" in cursor.statements[2][0]
    assert "INSERT INTO candidate_experiments" in cursor.statements[3][0]
    assert "INSERT INTO audit_events" in cursor.statements[4][0]
    assert connection.exit_exception is None

    cursor.rows = [{"manifest": manifest.model_dump(mode="json")}]
    assert repository.get_candidate_by_baseline(
        manifest.organization_id,
        manifest.project_id,
        manifest.baseline_experiment_id,
    ) == manifest
    assert "FROM candidate_experiments" in cursor.statements[6][0]
    assert repository.list_candidate_experiments(
        manifest.organization_id,
        manifest.project_id,
    ) == [manifest]
    assert "FROM candidate_experiments" in cursor.statements[8][0]


def test_candidate_acceptance_updates_state_and_retains_transition_atomically(
    tmp_path: Path,
) -> None:
    candidate = nominated_candidate(tmp_path)
    decision = reviewer_decision(candidate, ApprovalDecisionKind.APPROVE)
    transition = create_candidate_acceptance_transition(
        transition_id="mst_99999999-9999-4999-8999-999999999999",
        candidate=candidate,
        decisions=[decision],
        triggering_decision=decision,
    )
    decision_evidence = contract_fingerprint(decision)
    decision_event_id = "aud_cccccccc-cccc-4ccc-8ccc-cccccccccccc"
    decision_event = AuditEvent(
        id=decision_event_id,
        organization_id=candidate.organization_id,
        actor_id=decision.decided_by,
        action=AuditAction.APPROVAL_DECIDED,
        resource_type=ResourceType.APPROVAL,
        resource_id=decision.approval_id,
        resource_evidence_sha256=decision_evidence,
        outcome=AuditOutcome.SUCCESS,
        occurred_at=decision.decided_at,
        correlation_id=decision.correlation_id,
        reason_code=None,
        policy_version="candidate-acceptance-v1",
        previous_event_id=None,
        payload_sha256=audit_payload_fingerprint(
            event_id=decision_event_id,
            organization_id=candidate.organization_id,
            actor_id=decision.decided_by,
            action=AuditAction.APPROVAL_DECIDED,
            resource_type=ResourceType.APPROVAL,
            resource_id=decision.approval_id,
            resource_evidence_sha256=decision_evidence,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=decision.decided_at,
            correlation_id=decision.correlation_id,
            policy_version="candidate-acceptance-v1",
        ),
    )
    transition_evidence = contract_fingerprint(transition)
    transition_event_id = "aud_dddddddd-dddd-4ddd-8ddd-dddddddddddd"
    transition_event = AuditEvent(
        id=transition_event_id,
        organization_id=candidate.organization_id,
        actor_id=decision.decided_by,
        action=AuditAction.MODEL_ACCEPTED,
        resource_type=ResourceType.MODEL_VERSION,
        resource_id=candidate.model_version_id,
        resource_evidence_sha256=transition_evidence,
        outcome=AuditOutcome.SUCCESS,
        occurred_at=decision.decided_at,
        correlation_id=decision.correlation_id,
        reason_code=None,
        policy_version="candidate-acceptance-v1",
        previous_event_id=decision_event_id,
        payload_sha256=audit_payload_fingerprint(
            event_id=transition_event_id,
            organization_id=candidate.organization_id,
            actor_id=decision.decided_by,
            action=AuditAction.MODEL_ACCEPTED,
            resource_type=ResourceType.MODEL_VERSION,
            resource_id=candidate.model_version_id,
            resource_evidence_sha256=transition_evidence,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=decision.decided_at,
            correlation_id=decision.correlation_id,
            policy_version="candidate-acceptance-v1",
            previous_event_id=decision_event_id,
        ),
    )
    cursor = FakeCursor(
        rows=[
            {
                "model_version_id": candidate.model_version_id,
                "state": "candidate",
            }
        ]
    )
    repository, connection = repository_with(cursor)

    assert repository.append_candidate_acceptance_decision(
        decision,
        decision_event,
        transition,
        transition_event,
    ) == decision
    assert "set_config" in cursor.statements[0][0]
    assert "FOR UPDATE OF mv" in cursor.statements[1][0]
    assert "INSERT INTO approval_decisions" in cursor.statements[2][0]
    assert "INSERT INTO audit_events" in cursor.statements[3][0]
    assert "UPDATE model_versions" in cursor.statements[4][0]
    assert "state = 'candidate'" in cursor.statements[4][0]
    assert "INSERT INTO candidate_acceptance_transitions" in cursor.statements[5][0]
    assert "INSERT INTO audit_events" in cursor.statements[6][0]
    assert connection.exit_exception is None

    state_cursor = FakeCursor(rows=[{"state": "accepted"}])
    state_repository, _ = repository_with(state_cursor)
    assert state_repository.get_model_version_state(
        candidate.organization_id,
        candidate.project_id,
        candidate.model_version_id,
    ).value == "accepted"
    assert "FROM model_versions" in state_cursor.statements[1][0]

    transition_cursor = FakeCursor(
        rows=[{"transition": transition.model_dump(mode="json")}]
    )
    transition_repository, _ = repository_with(transition_cursor)
    assert transition_repository.get_candidate_acceptance_transition(
        candidate.organization_id,
        candidate.project_id,
        candidate.model_version_id,
    ) == transition
    assert "FROM candidate_acceptance_transitions" in transition_cursor.statements[1][0]


def test_model_package_publish_locks_accepted_model_and_writes_audit_atomically(
    tmp_path: Path,
) -> None:
    store, proposal, prepared, candidate, transition = accepted_package_inputs(tmp_path)
    manifest = BentoMLModelPackageService(store, FakeModelPackager()).execute(
        candidate=candidate,
        acceptance_transition=transition,
        prepared=prepared,
        current_model_state=ModelVersionState.ACCEPTED,
    )
    evidence = contract_fingerprint(manifest)
    event_id = "aud_eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
    event = AuditEvent(
        id=event_id,
        organization_id=manifest.organization_id,
        actor_id=manifest.created_by,
        action=AuditAction.DEPLOYMENT_PACKAGED,
        resource_type=ResourceType.DEPLOYMENT,
        resource_id=manifest.deployment_id,
        resource_evidence_sha256=evidence,
        outcome=AuditOutcome.SUCCESS,
        occurred_at=manifest.created_at,
        correlation_id="corr-package-repository",
        reason_code=None,
        policy_version=BentoMLModelPackageService.version,
        previous_event_id=None,
        payload_sha256=audit_payload_fingerprint(
            event_id=event_id,
            organization_id=manifest.organization_id,
            actor_id=manifest.created_by,
            action=AuditAction.DEPLOYMENT_PACKAGED,
            resource_type=ResourceType.DEPLOYMENT,
            resource_id=manifest.deployment_id,
            resource_evidence_sha256=evidence,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=manifest.created_at,
            correlation_id="corr-package-repository",
            policy_version=BentoMLModelPackageService.version,
        ),
    )
    cursor = FakeCursor(
        rows=[
            {
                "state": "accepted",
                "transition_sha256": manifest.acceptance_transition_sha256,
            }
        ]
    )
    repository, connection = repository_with(cursor)

    assert repository.publish_model_package(
        manifest,
        event,
        "model-package-repository-0001",
    ) == manifest
    assert "set_config" in cursor.statements[0][0]
    assert "FOR UPDATE OF mv" in cursor.statements[1][0]
    assert "INSERT INTO model_packages" in cursor.statements[2][0]
    assert "INSERT INTO audit_events" in cursor.statements[3][0]
    assert connection.exit_exception is None

    cursor.rows = [{"manifest": manifest.model_dump(mode="json")}]
    assert repository.get_model_package_by_model(
        manifest.organization_id,
        manifest.project_id,
        manifest.model_version_id,
    ) == manifest
    assert "FROM model_packages" in cursor.statements[5][0]
    assert repository.list_model_packages(
        manifest.organization_id,
        manifest.project_id,
    ) == [manifest]
    assert "FROM model_packages" in cursor.statements[7][0]


def test_retrained_model_package_publish_locks_exact_acceptance_and_writes_audit_atomically(
    tmp_path: Path,
) -> None:
    store, prepared, incumbent, candidate, transition, _ = retrained_package_inputs(
        tmp_path
    )
    manifest = RetrainedBentoMLModelPackageService(
        store,
        FakeModelPackager(),
        clock=lambda: transition.transitioned_at,
    ).execute(
        candidate=candidate,
        acceptance_transition=transition,
        incumbent_package=incumbent,
        prepared=prepared,
        current_model_state=ModelVersionState.ACCEPTED,
    )
    evidence = contract_fingerprint(manifest)
    event_id = "aud_12121212-1212-4121-8121-121212121212"
    previous_event_id = "aud_34343434-3434-4343-8343-343434343434"
    event = AuditEvent(
        id=event_id,
        organization_id=manifest.organization_id,
        actor_id=manifest.created_by,
        action=AuditAction.DEPLOYMENT_PACKAGED,
        resource_type=ResourceType.DEPLOYMENT,
        resource_id=manifest.deployment_id,
        resource_evidence_sha256=evidence,
        outcome=AuditOutcome.SUCCESS,
        occurred_at=manifest.created_at,
        correlation_id="corr-retrained-package-repository",
        reason_code=None,
        policy_version=RetrainedBentoMLModelPackageService.version,
        previous_event_id=previous_event_id,
        payload_sha256=audit_payload_fingerprint(
            event_id=event_id,
            organization_id=manifest.organization_id,
            actor_id=manifest.created_by,
            action=AuditAction.DEPLOYMENT_PACKAGED,
            resource_type=ResourceType.DEPLOYMENT,
            resource_id=manifest.deployment_id,
            resource_evidence_sha256=evidence,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=manifest.created_at,
            correlation_id="corr-retrained-package-repository",
            policy_version=RetrainedBentoMLModelPackageService.version,
            previous_event_id=previous_event_id,
        ),
    )
    cursor = FakeCursor(
        rows=[
            {
                "state": "accepted",
                "candidate_manifest": candidate.model_dump(mode="json"),
                "acceptance_transition": transition.model_dump(mode="json"),
                "incumbent_manifest": incumbent.model_dump(mode="json"),
            }
        ]
    )
    repository, connection = repository_with(cursor)

    assert repository.publish_retrained_model_package(
        manifest,
        event,
        "retrained-package-repository-0001",
    ) == manifest
    assert "set_config" in cursor.statements[0][0]
    assert "FOR UPDATE OF mv" in cursor.statements[1][0]
    assert "retrained_challenger_candidates" in cursor.statements[1][0]
    assert "retrained_candidate_acceptance_transitions" in cursor.statements[1][0]
    assert "INSERT INTO retrained_model_packages" in cursor.statements[2][0]
    assert "INSERT INTO audit_events" in cursor.statements[3][0]
    assert connection.exit_exception is None

    cursor.rows = [{"manifest": manifest.model_dump(mode="json")}]
    assert repository.get_retrained_model_package_by_model(
        manifest.organization_id,
        manifest.project_id,
        manifest.model_version_id,
    ) == manifest
    assert "FROM retrained_model_packages" in cursor.statements[5][0]
    assert repository.get_retrained_model_package(
        manifest.organization_id,
        manifest.project_id,
        manifest.deployment_id,
    ) == manifest
    assert "FROM retrained_model_packages" in cursor.statements[7][0]
    assert repository.list_retrained_model_packages(
        manifest.organization_id,
        manifest.project_id,
    ) == [manifest]
    assert "ORDER BY created_at DESC" in cursor.statements[9][0]


def test_batch_prediction_publish_locks_exact_package_and_writes_audit_atomically(
    tmp_path: Path,
) -> None:
    store, proposal, prepared, candidate, transition = accepted_package_inputs(tmp_path)
    package = BentoMLModelPackageService(store, FakeModelPackager()).execute(
        candidate=candidate,
        acceptance_transition=transition,
        prepared=prepared,
        current_model_state=ModelVersionState.ACCEPTED,
    )
    manifest = BatchPredictionService(
        store,
        FakeBatchPredictionRuntime(),
        clock=lambda: package.created_at,
    ).execute(
        package=package,
        raw_csv=batch_csv(package.serving_input_columns),
        entity_key_column="customer_ref",
        event_time_column="event_time",
        requested_by="usr_88888888-8888-4888-8888-888888888888",
        submitted_at=package.created_at,
        correlation_id="corr-batch-repository",
        idempotency_key="batch-repository-0001",
    )
    evidence = contract_fingerprint(manifest)
    event_id = "aud_ffffffff-ffff-4fff-8fff-ffffffffffff"
    event = AuditEvent(
        id=event_id,
        organization_id=manifest.organization_id,
        actor_id=manifest.executed_by,
        action=AuditAction.BATCH_PREDICTION_COMPLETED,
        resource_type=ResourceType.RUN,
        resource_id=manifest.batch_job_id,
        resource_evidence_sha256=evidence,
        outcome=AuditOutcome.SUCCESS,
        occurred_at=manifest.completed_at,
        correlation_id="corr-batch-repository",
        reason_code=None,
        policy_version=BatchPredictionService.version,
        previous_event_id=None,
        payload_sha256=audit_payload_fingerprint(
            event_id=event_id,
            organization_id=manifest.organization_id,
            actor_id=manifest.executed_by,
            action=AuditAction.BATCH_PREDICTION_COMPLETED,
            resource_type=ResourceType.RUN,
            resource_id=manifest.batch_job_id,
            resource_evidence_sha256=evidence,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=manifest.completed_at,
            correlation_id="corr-batch-repository",
            policy_version=BatchPredictionService.version,
        ),
    )
    cursor = FakeCursor(
        rows=[
            {
                "state": "package_validated",
                "model_version_id": manifest.model_version_id,
                "manifest_sha256": manifest.package_manifest_sha256,
            }
        ]
    )
    repository, connection = repository_with(cursor)

    assert repository.publish_batch_prediction(manifest, event) == manifest
    assert "set_config" in cursor.statements[0][0]
    assert "FROM model_packages" in cursor.statements[1][0]
    assert "FOR SHARE" not in cursor.statements[1][0]
    assert "INSERT INTO batch_prediction_jobs" in cursor.statements[2][0]
    assert "INSERT INTO audit_events" in cursor.statements[3][0]
    assert connection.exit_exception is None

    cursor.rows = [{"manifest": manifest.model_dump(mode="json")}]
    assert repository.get_batch_prediction_by_key(
        manifest.organization_id,
        manifest.project_id,
        manifest.idempotency_key,
    ) == manifest
    assert "FROM batch_prediction_jobs" in cursor.statements[5][0]
    assert repository.get_batch_prediction(
        manifest.organization_id,
        manifest.project_id,
        manifest.batch_job_id,
    ) == manifest
    assert repository.list_batch_predictions(
        manifest.organization_id,
        manifest.project_id,
    ) == [manifest]


def test_durable_batch_submission_and_transition_are_atomic_and_append_only(
    tmp_path: Path,
) -> None:
    store, _, prepared, candidate, acceptance = accepted_package_inputs(tmp_path)
    package = BentoMLModelPackageService(store, FakeModelPackager()).execute(
        candidate=candidate,
        acceptance_transition=acceptance,
        prepared=prepared,
        current_model_state=ModelVersionState.ACCEPTED,
    )
    service = BatchPredictionService(
        store,
        FakeBatchPredictionRuntime(),
        clock=lambda: package.created_at,
    )
    submission = service.stage_submission(
        package=package,
        raw_csv=batch_csv(package.serving_input_columns),
        entity_key_column="customer_ref",
        event_time_column="event_time",
        requested_by="usr_88888888-8888-4888-8888-888888888888",
        submitted_at=package.created_at,
        correlation_id="corr-durable-repository",
        idempotency_key="durable-repository-0001",
    )
    package_row = {
        "state": "package_validated",
        "model_version_id": package.model_version_id,
        "manifest_sha256": contract_fingerprint(package),
    }
    cursor = FakeCursor(rows=[package_row])
    repository, connection = repository_with(cursor)
    coordinator = BatchExecutionCoordinator(
        repository,
        store,
        FakeBatchPredictionRuntime(),
        InlineBatchOrchestrator(clock=lambda: package.created_at),
        clock=lambda: package.created_at,
    )
    submitted = coordinator._new_transition(
        submission=submission,
        attempt_number=1,
        sequence=1,
        state=BatchExecutionState.SUBMITTED,
        actor_id=submission.requested_by,
        retry_of_attempt_id=None,
    )
    submitted_event = coordinator._transition_event(
        submission,
        submitted,
        previous_event_id=None,
    )

    assert repository.publish_batch_submission(
        submission,
        submitted,
        submitted_event,
    ) == submission
    assert "FOR SHARE" not in cursor.statements[1][0]
    assert "INSERT INTO batch_prediction_submissions" in cursor.statements[2][0]
    assert "INSERT INTO batch_prediction_attempt_transitions" in cursor.statements[3][0]
    assert "INSERT INTO audit_events" in cursor.statements[4][0]
    assert connection.exit_exception is None

    queued = coordinator._new_transition(
        submission=submission,
        attempt_number=1,
        sequence=2,
        state=BatchExecutionState.QUEUED,
        actor_id=coordinator.service_actor_id,
        retry_of_attempt_id=None,
        orchestrator_run_id="dagster-run-repository",
    )
    queued_event = coordinator._transition_event(
        submission,
        queued,
        previous_event_id=coordinator._event_id(submitted),
    )
    transition_cursor = SequencedCursor(
        [
            [{"submission": submission.model_dump(mode="json")}],
            [{"transition": submitted.model_dump(mode="json")}],
        ]
    )
    transition_repository, transition_connection = repository_with(transition_cursor)
    assert transition_repository.append_batch_attempt_transition(
        queued,
        queued_event,
    ) == queued
    assert "FOR UPDATE" not in transition_cursor.statements[1][0]
    assert "ORDER BY attempt_number, sequence" in transition_cursor.statements[2][0]
    assert "INSERT INTO batch_prediction_attempt_transitions" in transition_cursor.statements[3][0]
    assert "INSERT INTO audit_events" in transition_cursor.statements[4][0]
    assert transition_connection.exit_exception is None

    retained_cursor = SequencedCursor(
        [
            [{"submission": submission.model_dump(mode="json")}],
            [
                {"transition": submitted.model_dump(mode="json")},
                {"transition": queued.model_dump(mode="json")},
            ],
        ]
    )
    retained_repository, retained_connection = repository_with(retained_cursor)
    assert retained_repository.append_batch_attempt_transition(
        queued,
        queued_event,
    ) == queued
    assert len(retained_cursor.statements) == 3
    assert retained_connection.exit_exception is None
