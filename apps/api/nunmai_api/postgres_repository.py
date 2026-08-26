"""PostgreSQL repository with transaction-scoped tenant enforcement."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import datetime
import json
from typing import Any, Protocol

from nunmai_api.models import AuditEvent, Project
from nunmai_api.repository import (
    ApprovalDecisionConflictError,
    BaselineExperimentConflictError,
    BatchExecutionConflictError,
    CandidateAcceptanceConflictError,
    BatchPredictionConflictError,
    CandidateExperimentConflictError,
    DuplicateProjectNameError,
    OrganizationNotFoundError,
    PredictionDesignConflictError,
    PreparedDatasetConflictError,
    ModelPackageConflictError,
    DelayedLabelConflictError,
    ArtifactOrphanConflictError,
    MonitoringReportConflictError,
    MonitoringAlertConflictError,
    RetrainingComparisonConflictError,
    RetrainedCandidateConflictError,
    RetrainedModelPackageConflictError,
    Repository,
)
from nunmai_contracts.baseline import BaselineExperimentManifest
from nunmai_contracts.artifact_retention import (
    ArtifactOrphanCandidate,
    ArtifactOrphanResolution,
)
from nunmai_contracts.batch_prediction import BatchPredictionManifest
from nunmai_contracts.batch_execution import (
    BatchAttemptTransition,
    BatchExecutionState,
    BatchPredictionSubmission,
    build_batch_prediction_job,
)
from nunmai_contracts.candidate import CandidateExperimentManifest
from nunmai_contracts.candidate_acceptance import CandidateAcceptanceTransition
from nunmai_contracts.governance import ApprovalDecision, ModelVersionState
from nunmai_contracts.model_package import ModelPackageManifest
from nunmai_contracts.monitoring import (
    DelayedLabelBatchManifest,
    MonitoringReportManifest,
)
from nunmai_contracts.monitoring_alert import MonitoringAlertEvaluationManifest
from nunmai_contracts.prediction_design import PredictionDesignProposal
from nunmai_contracts.prepared_dataset import PreparedDatasetManifest
from nunmai_contracts.profile import SnapshotProfileResult
from nunmai_contracts.retraining_execution import (
    RetrainingCandidateComparisonManifest,
)
from nunmai_contracts.retraining_acceptance import (
    RetrainedCandidateAcceptanceTransition,
    RetrainedChallengerCandidate,
)
from nunmai_contracts.retrained_model_package import RetrainedModelPackageManifest
from nunmai_contracts.source_snapshot import contract_fingerprint


class Cursor(Protocol):
    def __enter__(self) -> "Cursor": ...

    def __exit__(self, *args: object) -> None: ...

    def execute(self, query: str, params: object = None) -> Any: ...

    def fetchall(self) -> list[dict[str, Any]]: ...


class Connection(Protocol):
    def __enter__(self) -> "Connection": ...

    def __exit__(self, *args: object) -> None: ...

    def cursor(self) -> Cursor: ...


ConnectionFactory = Callable[[], AbstractContextManager[Connection]]


class PostgresRepository(Repository):
    """Persist tenant data only after setting local transaction context."""

    def __init__(
        self,
        database_url: str,
        connection_factory: ConnectionFactory | None = None,
    ) -> None:
        if not database_url and connection_factory is None:
            raise ValueError("database_url is required")
        self._database_url = database_url
        self._connection_factory = connection_factory

    def _connect(self) -> AbstractContextManager[Connection]:
        if self._connection_factory is not None:
            return self._connection_factory()

        import psycopg
        from psycopg.rows import dict_row

        return psycopg.connect(self._database_url, row_factory=dict_row)

    @staticmethod
    def _set_tenant(cursor: Cursor, organization_id: str) -> None:
        # The third argument makes the setting transaction-local, equivalent to
        # SET LOCAL, so pooled connections cannot leak tenant context.
        cursor.execute(
            "SELECT set_config('app.current_organization_id', %s, true)",
            (organization_id,),
        )

    def create_project(self, project: Project, event: AuditEvent) -> Project:
        try:
            with self._connect() as connection:
                with connection.cursor() as cursor:
                    self._set_tenant(cursor, project.organization_id)
                    cursor.execute(
                        """
                        INSERT INTO projects (
                            id, organization_id, name, description, prediction_goal,
                            status, created_at, created_by, schema_version
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            project.id,
                            project.organization_id,
                            project.name,
                            project.description,
                            project.prediction_goal,
                            project.status,
                            project.created_at,
                            project.created_by,
                            project.schema_version,
                        ),
                    )
                    cursor.execute(
                        """
                        INSERT INTO audit_events (
                            id, organization_id, actor_id, action, resource_type,
                            resource_id, resource_evidence_sha256, outcome, occurred_at,
                            correlation_id, reason_code, policy_version, previous_event_id,
                            payload_sha256, schema_version
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s
                        )
                        """,
                        (
                            event.id,
                            event.organization_id,
                            event.actor_id,
                            event.action,
                            event.resource_type,
                            event.resource_id,
                            event.resource_evidence_sha256,
                            event.outcome,
                            event.occurred_at,
                            event.correlation_id,
                            event.reason_code,
                            event.policy_version,
                            event.previous_event_id,
                            event.payload_sha256,
                            event.schema_version,
                        ),
                    )
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "23505":
                raise DuplicateProjectNameError(project.name) from exc
            if getattr(exc, "sqlstate", None) == "23503":
                raise OrganizationNotFoundError(project.organization_id) from exc
            raise
        return project

    def list_projects(self, organization_id: str) -> list[Project]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT id, organization_id, name, description, prediction_goal,
                           status, created_at, created_by, schema_version
                    FROM projects
                    ORDER BY created_at DESC
                    """
                )
                return [Project.model_validate(row) for row in cursor.fetchall()]

    def get_project(self, organization_id: str, project_id: str) -> Project | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT id, organization_id, name, description, prediction_goal,
                           status, created_at, created_by, schema_version
                    FROM projects
                    WHERE id = %s
                    """,
                    (project_id,),
                )
                rows = cursor.fetchall()
                return Project.model_validate(rows[0]) if rows else None

    def publish_snapshot_profile(
        self,
        result: SnapshotProfileResult,
        event: AuditEvent,
        idempotency_key: str,
    ) -> SnapshotProfileResult:
        profile = result.profile
        snapshot = result.snapshot
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, profile.organization_id)
                cursor.execute(
                    """
                    INSERT INTO snapshot_profiles (
                        dataset_version_id, organization_id, project_id, source_id,
                        run_id, profile_id, source_definition, snapshot_manifest,
                        profile, snapshot_manifest_sha256, profile_sha256,
                        idempotency_key, created_at, created_by, schema_version
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb,
                        %s::jsonb, %s, %s, %s, %s, %s, %s
                    )
                    ON CONFLICT (dataset_version_id) DO NOTHING
                    """,
                    (
                        snapshot.dataset_version_id,
                        snapshot.organization_id,
                        snapshot.project_id,
                        snapshot.source_id,
                        snapshot.run_id,
                        profile.profile_id,
                        json.dumps(result.source.model_dump(mode="json"), sort_keys=True),
                        json.dumps(snapshot.model_dump(mode="json"), sort_keys=True),
                        json.dumps(profile.model_dump(mode="json"), sort_keys=True),
                        contract_fingerprint(snapshot),
                        contract_fingerprint(profile),
                        idempotency_key,
                        profile.created_at,
                        profile.created_by,
                        result.schema_version,
                    ),
                )
                cursor.execute(
                    """
                    INSERT INTO audit_events (
                        id, organization_id, actor_id, action, resource_type,
                        resource_id, resource_evidence_sha256, outcome, occurred_at,
                        correlation_id, reason_code, policy_version, previous_event_id,
                        payload_sha256, schema_version
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s, %s
                    )
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (
                        event.id,
                        event.organization_id,
                        event.actor_id,
                        event.action,
                        event.resource_type,
                        event.resource_id,
                        event.resource_evidence_sha256,
                        event.outcome,
                        event.occurred_at,
                        event.correlation_id,
                        event.reason_code,
                        event.policy_version,
                        event.previous_event_id,
                        event.payload_sha256,
                        event.schema_version,
                    ),
                )
        return result

    def list_snapshot_profiles(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[SnapshotProfileResult]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT source_definition, snapshot_manifest, profile
                    FROM snapshot_profiles
                    WHERE project_id = %s
                    ORDER BY created_at DESC
                    """,
                    (project_id,),
                )
                return [
                    SnapshotProfileResult(
                        source=row["source_definition"],
                        snapshot=row["snapshot_manifest"],
                        profile=row["profile"],
                    )
                    for row in cursor.fetchall()
                ]

    def get_snapshot_profile(
        self,
        organization_id: str,
        project_id: str,
        dataset_version_id: str,
    ) -> SnapshotProfileResult | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT source_definition, snapshot_manifest, profile
                    FROM snapshot_profiles
                    WHERE project_id = %s AND dataset_version_id = %s
                    """,
                    (project_id, dataset_version_id),
                )
                rows = cursor.fetchall()
                if not rows:
                    return None
                row = rows[0]
                return SnapshotProfileResult(
                    source=row["source_definition"],
                    snapshot=row["snapshot_manifest"],
                    profile=row["profile"],
                )

    def publish_prediction_design(
        self,
        proposal: PredictionDesignProposal,
        events: list[AuditEvent],
        idempotency_key: str,
    ) -> PredictionDesignProposal:
        approval = proposal.approval_request
        try:
            with self._connect() as connection:
                with connection.cursor() as cursor:
                    self._set_tenant(cursor, proposal.organization_id)
                    cursor.execute(
                        """
                        INSERT INTO approval_requests (
                            id, organization_id, project_id, kind, subject_type,
                            subject_id, request_fingerprint, evidence, policy_snapshot,
                            requested_by, requested_at, expires_at, correlation_id,
                            idempotency_key, schema_version
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb,
                            %s, %s, %s, %s, %s, %s
                        )
                        ON CONFLICT (id) DO NOTHING
                        """,
                        (
                            approval.approval_id,
                            approval.organization_id,
                            approval.project_id,
                            approval.kind,
                            approval.subject.resource_type,
                            approval.subject.resource_id,
                            proposal.approval_request_sha256,
                            json.dumps(
                                [item.model_dump(mode="json") for item in approval.evidence],
                                sort_keys=True,
                            ),
                            json.dumps(approval.policy.model_dump(mode="json"), sort_keys=True),
                            approval.requested_by,
                            approval.requested_at,
                            approval.expires_at,
                            approval.correlation_id,
                            approval.idempotency_key,
                            approval.schema_version,
                        ),
                    )
                    cursor.execute(
                        """
                        INSERT INTO prediction_designs (
                            plan_id, organization_id, project_id, dataset_version_id,
                            profile_id, approval_id, proposal, request_fingerprint,
                            profile_sha256, plan_sha256, approval_request_sha256,
                            idempotency_key, created_at, created_by, schema_version
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s,
                            %s, %s, %s, %s, %s, %s
                        )
                        ON CONFLICT (plan_id) DO NOTHING
                        """,
                        (
                            proposal.plan.plan_id,
                            proposal.organization_id,
                            proposal.project_id,
                            proposal.dataset_version_id,
                            proposal.profile_id,
                            approval.approval_id,
                            json.dumps(proposal.model_dump(mode="json"), sort_keys=True),
                            proposal.request_fingerprint,
                            proposal.profile_sha256,
                            proposal.plan_sha256,
                            proposal.approval_request_sha256,
                            idempotency_key,
                            approval.requested_at,
                            approval.requested_by,
                            proposal.schema_version,
                        ),
                    )
                    for event in events:
                        cursor.execute(
                            """
                            INSERT INTO audit_events (
                                id, organization_id, actor_id, action, resource_type,
                                resource_id, resource_evidence_sha256, outcome,
                                occurred_at, correlation_id, reason_code,
                                policy_version, previous_event_id, payload_sha256,
                                schema_version
                            ) VALUES (
                                %s, %s, %s, %s, %s, %s, %s, %s,
                                %s, %s, %s, %s, %s, %s, %s
                            )
                            ON CONFLICT (id) DO NOTHING
                            """,
                            (
                                event.id,
                                event.organization_id,
                                event.actor_id,
                                event.action,
                                event.resource_type,
                                event.resource_id,
                                event.resource_evidence_sha256,
                                event.outcome,
                                event.occurred_at,
                                event.correlation_id,
                                event.reason_code,
                                event.policy_version,
                                event.previous_event_id,
                                event.payload_sha256,
                                event.schema_version,
                            ),
                        )
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "23505":
                raise PredictionDesignConflictError(proposal.plan.plan_id) from exc
            raise
        return proposal

    def list_prediction_designs(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[PredictionDesignProposal]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT proposal
                    FROM prediction_designs
                    WHERE project_id = %s
                    ORDER BY created_at DESC
                    """,
                    (project_id,),
                )
                return [
                    PredictionDesignProposal.model_validate(row["proposal"])
                    for row in cursor.fetchall()
                ]

    def get_prediction_design(
        self,
        organization_id: str,
        project_id: str,
        plan_id: str,
    ) -> PredictionDesignProposal | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT proposal
                    FROM prediction_designs
                    WHERE project_id = %s AND plan_id = %s
                    """,
                    (project_id, plan_id),
                )
                rows = cursor.fetchall()
                if not rows:
                    return None
                return PredictionDesignProposal.model_validate(rows[0]["proposal"])

    def list_approval_decisions(
        self,
        organization_id: str,
        approval_id: str,
    ) -> list[ApprovalDecision]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT id AS decision_id, approval_id, organization_id,
                           project_id, decision, decided_by, actor_roles,
                           decided_at, rationale, request_fingerprint,
                           correlation_id, schema_version
                    FROM approval_decisions
                    WHERE approval_id = %s
                    ORDER BY decided_at, id
                    """,
                    (approval_id,),
                )
                return [
                    ApprovalDecision.model_validate(row) for row in cursor.fetchall()
                ]

    def get_approval_decision_by_actor(
        self,
        organization_id: str,
        approval_id: str,
        actor_id: str,
    ) -> ApprovalDecision | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT id AS decision_id, approval_id, organization_id,
                           project_id, decision, decided_by, actor_roles,
                           decided_at, rationale, request_fingerprint,
                           correlation_id, schema_version
                    FROM approval_decisions
                    WHERE approval_id = %s AND decided_by = %s
                    """,
                    (approval_id, actor_id),
                )
                rows = cursor.fetchall()
                return ApprovalDecision.model_validate(rows[0]) if rows else None

    def append_approval_decision(
        self,
        decision: ApprovalDecision,
        event: AuditEvent,
    ) -> ApprovalDecision:
        try:
            with self._connect() as connection:
                with connection.cursor() as cursor:
                    self._set_tenant(cursor, decision.organization_id)
                    cursor.execute(
                        """
                        INSERT INTO approval_decisions (
                            id, approval_id, organization_id, project_id,
                            decision, decided_by, actor_roles, decided_at,
                            rationale, request_fingerprint, correlation_id,
                            schema_version
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s
                        )
                        """,
                        (
                            decision.decision_id,
                            decision.approval_id,
                            decision.organization_id,
                            decision.project_id,
                            decision.decision,
                            decision.decided_by,
                            list(decision.actor_roles),
                            decision.decided_at,
                            decision.rationale,
                            decision.request_fingerprint,
                            decision.correlation_id,
                            decision.schema_version,
                        ),
                    )
                    cursor.execute(
                        """
                        INSERT INTO audit_events (
                            id, organization_id, actor_id, action, resource_type,
                            resource_id, resource_evidence_sha256, outcome,
                            occurred_at, correlation_id, reason_code,
                            policy_version, previous_event_id, payload_sha256,
                            schema_version
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s
                        )
                        """,
                        (
                            event.id,
                            event.organization_id,
                            event.actor_id,
                            event.action,
                            event.resource_type,
                            event.resource_id,
                            event.resource_evidence_sha256,
                            event.outcome,
                            event.occurred_at,
                            event.correlation_id,
                            event.reason_code,
                            event.policy_version,
                            event.previous_event_id,
                            event.payload_sha256,
                            event.schema_version,
                        ),
                    )
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "23505":
                raise ApprovalDecisionConflictError(decision.decided_by) from exc
            raise
        return decision

    def get_prepared_dataset_by_key(
        self,
        organization_id: str,
        project_id: str,
        idempotency_key: str,
    ) -> PreparedDatasetManifest | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest
                    FROM prepared_datasets
                    WHERE project_id = %s AND idempotency_key = %s
                    """,
                    (project_id, idempotency_key),
                )
                rows = cursor.fetchall()
                if not rows:
                    return None
                return PreparedDatasetManifest.model_validate(rows[0]["manifest"])

    def list_prepared_datasets(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[PreparedDatasetManifest]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest
                    FROM prepared_datasets
                    WHERE project_id = %s
                    ORDER BY created_at DESC, preparation_run_id DESC
                    """,
                    (project_id,),
                )
                return [
                    PreparedDatasetManifest.model_validate(row["manifest"])
                    for row in cursor.fetchall()
                ]

    def publish_prepared_dataset(
        self,
        manifest: PreparedDatasetManifest,
        event: AuditEvent,
        idempotency_key: str,
    ) -> PreparedDatasetManifest:
        try:
            with self._connect() as connection:
                with connection.cursor() as cursor:
                    self._set_tenant(cursor, manifest.organization_id)
                    cursor.execute(
                        """
                        INSERT INTO prepared_datasets (
                            preparation_run_id, organization_id, project_id,
                            plan_id, dataset_version_id, approval_id, manifest,
                            manifest_sha256, idempotency_key, authorized_at,
                            created_at, created_by, schema_version
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s::jsonb,
                            %s, %s, %s, %s, %s, %s
                        )
                        """,
                        (
                            manifest.preparation_run_id,
                            manifest.organization_id,
                            manifest.project_id,
                            manifest.plan_id,
                            manifest.dataset_version_id,
                            manifest.approval_id,
                            json.dumps(manifest.model_dump(mode="json"), sort_keys=True),
                            contract_fingerprint(manifest),
                            idempotency_key,
                            manifest.authorized_at,
                            manifest.created_at,
                            manifest.created_by,
                            manifest.schema_version,
                        ),
                    )
                    cursor.execute(
                        """
                        INSERT INTO audit_events (
                            id, organization_id, actor_id, action, resource_type,
                            resource_id, resource_evidence_sha256, outcome,
                            occurred_at, correlation_id, reason_code,
                            policy_version, previous_event_id, payload_sha256,
                            schema_version
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s
                        )
                        """,
                        (
                            event.id,
                            event.organization_id,
                            event.actor_id,
                            event.action,
                            event.resource_type,
                            event.resource_id,
                            event.resource_evidence_sha256,
                            event.outcome,
                            event.occurred_at,
                            event.correlation_id,
                            event.reason_code,
                            event.policy_version,
                            event.previous_event_id,
                            event.payload_sha256,
                            event.schema_version,
                        ),
                    )
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "23505":
                raise PreparedDatasetConflictError(idempotency_key) from exc
            raise
        return manifest

    def get_prepared_dataset(
        self,
        organization_id: str,
        project_id: str,
        preparation_run_id: str,
    ) -> PreparedDatasetManifest | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest
                    FROM prepared_datasets
                    WHERE project_id = %s AND preparation_run_id = %s
                    """,
                    (project_id, preparation_run_id),
                )
                rows = cursor.fetchall()
                if not rows:
                    return None
                return PreparedDatasetManifest.model_validate(rows[0]["manifest"])

    def get_baseline_by_preparation(
        self,
        organization_id: str,
        project_id: str,
        preparation_run_id: str,
    ) -> BaselineExperimentManifest | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest
                    FROM baseline_experiments
                    WHERE project_id = %s AND preparation_run_id = %s
                    """,
                    (project_id, preparation_run_id),
                )
                rows = cursor.fetchall()
                if not rows:
                    return None
                return BaselineExperimentManifest.model_validate(rows[0]["manifest"])

    def list_baseline_experiments(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[BaselineExperimentManifest]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest
                    FROM baseline_experiments
                    WHERE project_id = %s
                    ORDER BY created_at DESC, experiment_id DESC
                    """,
                    (project_id,),
                )
                return [
                    BaselineExperimentManifest.model_validate(row["manifest"])
                    for row in cursor.fetchall()
                ]

    def publish_baseline_experiment(
        self,
        manifest: BaselineExperimentManifest,
        event: AuditEvent,
        idempotency_key: str,
    ) -> BaselineExperimentManifest:
        try:
            with self._connect() as connection:
                with connection.cursor() as cursor:
                    self._set_tenant(cursor, manifest.organization_id)
                    cursor.execute(
                        """
                        INSERT INTO model_versions (
                            id, organization_id, project_id, state,
                            model_manifest_sha256, created_at, created_by,
                            schema_version
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            manifest.model_version_id,
                            manifest.organization_id,
                            manifest.project_id,
                            manifest.model_state,
                            contract_fingerprint(manifest),
                            manifest.created_at,
                            manifest.created_by,
                            manifest.schema_version,
                        ),
                    )
                    cursor.execute(
                        """
                        INSERT INTO baseline_experiments (
                            experiment_id, organization_id, project_id,
                            training_run_id, preparation_run_id, plan_id,
                            model_version_id, manifest, manifest_sha256,
                            idempotency_key, authorized_at, created_at, created_by,
                            schema_version
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s::jsonb,
                            %s, %s, %s, %s, %s, %s
                        )
                        """,
                        (
                            manifest.experiment_id,
                            manifest.organization_id,
                            manifest.project_id,
                            manifest.training_run_id,
                            manifest.preparation_run_id,
                            manifest.plan_id,
                            manifest.model_version_id,
                            json.dumps(manifest.model_dump(mode="json"), sort_keys=True),
                            contract_fingerprint(manifest),
                            idempotency_key,
                            manifest.authorized_at,
                            manifest.created_at,
                            manifest.created_by,
                            manifest.schema_version,
                        ),
                    )
                    cursor.execute(
                        """
                        INSERT INTO audit_events (
                            id, organization_id, actor_id, action, resource_type,
                            resource_id, resource_evidence_sha256, outcome,
                            occurred_at, correlation_id, reason_code,
                            policy_version, previous_event_id, payload_sha256,
                            schema_version
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s
                        )
                        """,
                        (
                            event.id,
                            event.organization_id,
                            event.actor_id,
                            event.action,
                            event.resource_type,
                            event.resource_id,
                            event.resource_evidence_sha256,
                            event.outcome,
                            event.occurred_at,
                            event.correlation_id,
                            event.reason_code,
                            event.policy_version,
                            event.previous_event_id,
                            event.payload_sha256,
                            event.schema_version,
                        ),
                    )
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "23505":
                raise BaselineExperimentConflictError(idempotency_key) from exc
            raise
        return manifest

    def get_candidate_by_baseline(
        self,
        organization_id: str,
        project_id: str,
        baseline_experiment_id: str,
    ) -> CandidateExperimentManifest | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest
                    FROM candidate_experiments
                    WHERE project_id = %s AND baseline_experiment_id = %s
                    """,
                    (project_id, baseline_experiment_id),
                )
                rows = cursor.fetchall()
                if not rows:
                    return None
                return CandidateExperimentManifest.model_validate(rows[0]["manifest"])

    def list_candidate_experiments(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[CandidateExperimentManifest]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest
                    FROM candidate_experiments
                    WHERE project_id = %s
                    ORDER BY created_at DESC, experiment_id DESC
                    """,
                    (project_id,),
                )
                return [
                    CandidateExperimentManifest.model_validate(row["manifest"])
                    for row in cursor.fetchall()
                ]

    def get_candidate_experiment(
        self,
        organization_id: str,
        project_id: str,
        experiment_id: str,
    ) -> CandidateExperimentManifest | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest
                    FROM candidate_experiments
                    WHERE project_id = %s AND experiment_id = %s
                    """,
                    (project_id, experiment_id),
                )
                rows = cursor.fetchall()
                if not rows:
                    return None
                return CandidateExperimentManifest.model_validate(rows[0]["manifest"])

    def publish_candidate_experiment(
        self,
        manifest: CandidateExperimentManifest,
        events: list[AuditEvent],
        idempotency_key: str,
    ) -> CandidateExperimentManifest:
        try:
            with self._connect() as connection:
                with connection.cursor() as cursor:
                    self._set_tenant(cursor, manifest.organization_id)
                    cursor.execute(
                        """
                        INSERT INTO model_versions (
                            id, organization_id, project_id, state,
                            model_manifest_sha256, created_at, created_by,
                            schema_version
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            manifest.model_version_id,
                            manifest.organization_id,
                            manifest.project_id,
                            manifest.model_state,
                            contract_fingerprint(manifest),
                            manifest.created_at,
                            manifest.created_by,
                            manifest.schema_version,
                        ),
                    )
                    approval = manifest.approval_request
                    if approval is not None:
                        assert manifest.approval_request_sha256 is not None
                        cursor.execute(
                            """
                            INSERT INTO approval_requests (
                                id, organization_id, project_id, kind,
                                subject_type, subject_id, request_fingerprint,
                                evidence, policy_snapshot, requested_by,
                                requested_at, expires_at, correlation_id,
                                idempotency_key, schema_version
                            ) VALUES (
                                %s, %s, %s, %s, %s, %s, %s,
                                %s::jsonb, %s::jsonb, %s, %s, %s, %s, %s, %s
                            )
                            """,
                            (
                                approval.approval_id,
                                approval.organization_id,
                                approval.project_id,
                                approval.kind,
                                approval.subject.resource_type,
                                approval.subject.resource_id,
                                manifest.approval_request_sha256,
                                json.dumps(
                                    [
                                        item.model_dump(mode="json")
                                        for item in approval.evidence
                                    ],
                                    sort_keys=True,
                                ),
                                json.dumps(
                                    approval.policy.model_dump(mode="json"),
                                    sort_keys=True,
                                ),
                                approval.requested_by,
                                approval.requested_at,
                                approval.expires_at,
                                approval.correlation_id,
                                approval.idempotency_key,
                                approval.schema_version,
                            ),
                        )
                    cursor.execute(
                        """
                        INSERT INTO candidate_experiments (
                            experiment_id, organization_id, project_id,
                            training_run_id, baseline_experiment_id,
                            preparation_run_id, plan_id, model_version_id,
                            approval_id, recommendation, manifest, manifest_sha256,
                            idempotency_key, authorized_at, created_at, created_by,
                            schema_version
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                            %s::jsonb, %s, %s, %s, %s, %s, %s
                        )
                        """,
                        (
                            manifest.experiment_id,
                            manifest.organization_id,
                            manifest.project_id,
                            manifest.training_run_id,
                            manifest.baseline_experiment_id,
                            manifest.preparation_run_id,
                            manifest.plan_id,
                            manifest.model_version_id,
                            (
                                manifest.approval_request.approval_id
                                if manifest.approval_request is not None
                                else None
                            ),
                            manifest.recommendation,
                            json.dumps(manifest.model_dump(mode="json"), sort_keys=True),
                            contract_fingerprint(manifest),
                            idempotency_key,
                            manifest.authorized_at,
                            manifest.created_at,
                            manifest.created_by,
                            manifest.schema_version,
                        ),
                    )
                    for event in events:
                        cursor.execute(
                            """
                            INSERT INTO audit_events (
                                id, organization_id, actor_id, action, resource_type,
                                resource_id, resource_evidence_sha256, outcome,
                                occurred_at, correlation_id, reason_code,
                                policy_version, previous_event_id, payload_sha256,
                                schema_version
                            ) VALUES (
                                %s, %s, %s, %s, %s, %s, %s, %s,
                                %s, %s, %s, %s, %s, %s, %s
                            )
                            """,
                            (
                                event.id,
                                event.organization_id,
                                event.actor_id,
                                event.action,
                                event.resource_type,
                                event.resource_id,
                                event.resource_evidence_sha256,
                                event.outcome,
                                event.occurred_at,
                                event.correlation_id,
                                event.reason_code,
                                event.policy_version,
                                event.previous_event_id,
                                event.payload_sha256,
                                event.schema_version,
                            ),
                        )
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "23505":
                raise CandidateExperimentConflictError(idempotency_key) from exc
            raise
        return manifest

    def get_model_version_state(
        self,
        organization_id: str,
        project_id: str,
        model_version_id: str,
    ) -> ModelVersionState | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT state
                    FROM model_versions
                    WHERE project_id = %s AND id = %s
                    """,
                    (project_id, model_version_id),
                )
                rows = cursor.fetchall()
                return ModelVersionState(rows[0]["state"]) if rows else None

    def get_candidate_acceptance_transition(
        self,
        organization_id: str,
        project_id: str,
        model_version_id: str,
    ) -> CandidateAcceptanceTransition | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT transition
                    FROM candidate_acceptance_transitions
                    WHERE project_id = %s AND model_version_id = %s
                    """,
                    (project_id, model_version_id),
                )
                rows = cursor.fetchall()
                if not rows:
                    return None
                return CandidateAcceptanceTransition.model_validate(
                    rows[0]["transition"]
                )

    def append_candidate_acceptance_decision(
        self,
        decision: ApprovalDecision,
        decision_event: AuditEvent,
        transition: CandidateAcceptanceTransition | None,
        transition_event: AuditEvent | None,
    ) -> ApprovalDecision:
        if (transition is None) != (transition_event is None):
            raise ValueError("transition evidence and audit event must be supplied together")
        try:
            with self._connect() as connection:
                with connection.cursor() as cursor:
                    self._set_tenant(cursor, decision.organization_id)
                    cursor.execute(
                        """
                        SELECT mv.id AS model_version_id, mv.state
                        FROM model_versions AS mv
                        JOIN candidate_experiments AS ce
                          ON ce.model_version_id = mv.id
                         AND ce.organization_id = mv.organization_id
                        WHERE ce.organization_id = %s AND ce.project_id = %s
                          AND ce.approval_id = %s
                        FOR UPDATE OF mv
                        """,
                        (
                            decision.organization_id,
                            decision.project_id,
                            decision.approval_id,
                        ),
                    )
                    locked = cursor.fetchall()
                    if len(locked) != 1 or locked[0]["state"] != "candidate":
                        raise CandidateAcceptanceConflictError(decision.approval_id)
                    cursor.execute(
                        """
                        INSERT INTO approval_decisions (
                            id, approval_id, organization_id, project_id,
                            decision, decided_by, actor_roles, decided_at,
                            rationale, request_fingerprint, correlation_id,
                            schema_version
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s
                        )
                        """,
                        (
                            decision.decision_id,
                            decision.approval_id,
                            decision.organization_id,
                            decision.project_id,
                            decision.decision,
                            decision.decided_by,
                            list(decision.actor_roles),
                            decision.decided_at,
                            decision.rationale,
                            decision.request_fingerprint,
                            decision.correlation_id,
                            decision.schema_version,
                        ),
                    )
                    self._insert_audit_event(cursor, decision_event)
                    if transition is not None:
                        assert transition_event is not None
                        if transition.model_version_id != locked[0]["model_version_id"]:
                            raise CandidateAcceptanceConflictError(
                                transition.model_version_id
                            )
                        cursor.execute(
                            """
                            UPDATE model_versions
                            SET state = %s
                            WHERE organization_id = %s AND project_id = %s
                              AND id = %s AND state = 'candidate'
                            """,
                            (
                                transition.to_state,
                                transition.organization_id,
                                transition.project_id,
                                transition.model_version_id,
                            ),
                        )
                        cursor.execute(
                            """
                            INSERT INTO candidate_acceptance_transitions (
                                transition_id, organization_id, project_id,
                                experiment_id, model_version_id, approval_id,
                                candidate_manifest_sha256,
                                approval_request_sha256, action, from_state,
                                to_state, triggering_decision_id,
                                qualifying_decision_ids, transitioned_at,
                                transitioned_by, correlation_id, transition,
                                transition_sha256, schema_version
                            ) VALUES (
                                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                                %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s
                            )
                            """,
                            (
                                transition.transition_id,
                                transition.organization_id,
                                transition.project_id,
                                transition.experiment_id,
                                transition.model_version_id,
                                transition.approval_id,
                                transition.candidate_manifest_sha256,
                                transition.approval_request_sha256,
                                transition.action,
                                transition.from_state,
                                transition.to_state,
                                transition.triggering_decision_id,
                                transition.approval_evaluation.qualifying_decision_ids,
                                transition.transitioned_at,
                                transition.transitioned_by,
                                transition.correlation_id,
                                json.dumps(
                                    transition.model_dump(mode="json"), sort_keys=True
                                ),
                                contract_fingerprint(transition),
                                transition.schema_version,
                            ),
                        )
                        self._insert_audit_event(cursor, transition_event)
        except CandidateAcceptanceConflictError:
            raise
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "23505":
                raise CandidateAcceptanceConflictError(decision.decided_by) from exc
            raise
        return decision

    def get_model_package_by_model(
        self,
        organization_id: str,
        project_id: str,
        model_version_id: str,
    ) -> ModelPackageManifest | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest
                    FROM model_packages
                    WHERE project_id = %s AND model_version_id = %s
                    """,
                    (project_id, model_version_id),
                )
                rows = cursor.fetchall()
                if not rows:
                    return None
                return ModelPackageManifest.model_validate(rows[0]["manifest"])

    def get_model_package(
        self,
        organization_id: str,
        project_id: str,
        deployment_id: str,
    ) -> ModelPackageManifest | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest
                    FROM model_packages
                    WHERE project_id = %s AND deployment_id = %s
                    """,
                    (project_id, deployment_id),
                )
                rows = cursor.fetchall()
                if not rows:
                    return None
                return ModelPackageManifest.model_validate(rows[0]["manifest"])

    def list_model_packages(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[ModelPackageManifest]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest
                    FROM model_packages
                    WHERE project_id = %s
                    ORDER BY created_at DESC, deployment_id DESC
                    """,
                    (project_id,),
                )
                return [
                    ModelPackageManifest.model_validate(row["manifest"])
                    for row in cursor.fetchall()
                ]

    def publish_model_package(
        self,
        manifest: ModelPackageManifest,
        event: AuditEvent,
        idempotency_key: str,
    ) -> ModelPackageManifest:
        try:
            with self._connect() as connection:
                with connection.cursor() as cursor:
                    self._set_tenant(cursor, manifest.organization_id)
                    cursor.execute(
                        """
                        SELECT mv.state, cat.transition_sha256
                        FROM model_versions AS mv
                        JOIN candidate_acceptance_transitions AS cat
                          ON cat.model_version_id = mv.id
                         AND cat.organization_id = mv.organization_id
                        WHERE mv.organization_id = %s AND mv.project_id = %s
                          AND mv.id = %s
                        FOR UPDATE OF mv
                        """,
                        (
                            manifest.organization_id,
                            manifest.project_id,
                            manifest.model_version_id,
                        ),
                    )
                    locked = cursor.fetchall()
                    if (
                        len(locked) != 1
                        or locked[0]["state"] != "accepted"
                        or locked[0]["transition_sha256"]
                        != manifest.acceptance_transition_sha256
                    ):
                        raise ModelPackageConflictError(manifest.model_version_id)
                    cursor.execute(
                        """
                        INSERT INTO model_packages (
                            deployment_id, organization_id, project_id,
                            packaging_run_id, experiment_id, model_version_id,
                            preparation_run_id, acceptance_transition_id,
                            state, image_digest, manifest, manifest_sha256,
                            idempotency_key, accepted_at, created_at, created_by,
                            schema_version
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s::jsonb, %s, %s, %s, %s, %s, %s
                        )
                        """,
                        (
                            manifest.deployment_id,
                            manifest.organization_id,
                            manifest.project_id,
                            manifest.packaging_run_id,
                            manifest.experiment_id,
                            manifest.model_version_id,
                            manifest.preparation_run_id,
                            manifest.acceptance_transition.transition_id,
                            manifest.state,
                            manifest.image.image_digest,
                            json.dumps(manifest.model_dump(mode="json"), sort_keys=True),
                            contract_fingerprint(manifest),
                            idempotency_key,
                            manifest.accepted_at,
                            manifest.created_at,
                            manifest.created_by,
                            manifest.schema_version,
                        ),
                    )
                    self._insert_audit_event(cursor, event)
        except ModelPackageConflictError:
            raise
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "23505":
                raise ModelPackageConflictError(idempotency_key) from exc
            raise
        return manifest

    def get_batch_prediction_by_key(
        self,
        organization_id: str,
        project_id: str,
        idempotency_key: str,
    ) -> BatchPredictionManifest | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest
                    FROM batch_prediction_jobs
                    WHERE project_id = %s AND idempotency_key = %s
                    """,
                    (project_id, idempotency_key),
                )
                rows = cursor.fetchall()
                if not rows:
                    return None
                return BatchPredictionManifest.model_validate(rows[0]["manifest"])

    def get_batch_prediction(
        self,
        organization_id: str,
        project_id: str,
        batch_job_id: str,
    ) -> BatchPredictionManifest | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest
                    FROM batch_prediction_jobs
                    WHERE project_id = %s AND batch_job_id = %s
                    """,
                    (project_id, batch_job_id),
                )
                rows = cursor.fetchall()
                if not rows:
                    return None
                return BatchPredictionManifest.model_validate(rows[0]["manifest"])

    def list_batch_predictions(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[BatchPredictionManifest]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest
                    FROM batch_prediction_jobs
                    WHERE project_id = %s
                    ORDER BY completed_at DESC, batch_job_id DESC
                    """,
                    (project_id,),
                )
                return [
                    BatchPredictionManifest.model_validate(row["manifest"])
                    for row in cursor.fetchall()
                ]

    def publish_batch_prediction(
        self,
        manifest: BatchPredictionManifest,
        event: AuditEvent,
    ) -> BatchPredictionManifest:
        try:
            with self._connect() as connection:
                with connection.cursor() as cursor:
                    self._set_tenant(cursor, manifest.organization_id)
                    cursor.execute(
                        """
                        SELECT manifest_sha256, model_version_id, state
                        FROM model_packages
                        WHERE organization_id = %s AND project_id = %s
                          AND deployment_id = %s
                        """,
                        (
                            manifest.organization_id,
                            manifest.project_id,
                            manifest.deployment_id,
                        ),
                    )
                    locked = cursor.fetchall()
                    if (
                        len(locked) != 1
                        or locked[0]["state"] != "package_validated"
                        or locked[0]["model_version_id"] != manifest.model_version_id
                        or locked[0]["manifest_sha256"]
                        != manifest.package_manifest_sha256
                    ):
                        raise BatchPredictionConflictError(manifest.deployment_id)
                    cursor.execute(
                        """
                        INSERT INTO batch_prediction_jobs (
                            batch_job_id, organization_id, project_id,
                            deployment_id, model_version_id, status,
                            package_manifest_sha256, input_sha256, output_sha256,
                            manifest, manifest_sha256, idempotency_key,
                            submitted_at, started_at, completed_at,
                            requested_by, executed_by, schema_version
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s, %s,
                            %s::jsonb, %s, %s, %s, %s, %s, %s, %s, %s
                        )
                        """,
                        (
                            manifest.batch_job_id,
                            manifest.organization_id,
                            manifest.project_id,
                            manifest.deployment_id,
                            manifest.model_version_id,
                            manifest.state,
                            manifest.package_manifest_sha256,
                            manifest.input_artifact.sha256,
                            manifest.output_artifact.sha256,
                            json.dumps(manifest.model_dump(mode="json"), sort_keys=True),
                            contract_fingerprint(manifest),
                            manifest.idempotency_key,
                            manifest.submitted_at,
                            manifest.started_at,
                            manifest.completed_at,
                            manifest.requested_by,
                            manifest.executed_by,
                            manifest.schema_version,
                        ),
                    )
                    self._insert_audit_event(cursor, event)
        except BatchPredictionConflictError:
            raise
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "23505":
                raise BatchPredictionConflictError(manifest.idempotency_key) from exc
            raise
        return manifest

    def get_batch_submission_by_key(
        self,
        organization_id: str,
        project_id: str,
        idempotency_key: str,
    ) -> BatchPredictionSubmission | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT submission
                    FROM batch_prediction_submissions
                    WHERE project_id = %s AND idempotency_key = %s
                    """,
                    (project_id, idempotency_key),
                )
                rows = cursor.fetchall()
                if not rows:
                    return None
                return BatchPredictionSubmission.model_validate(rows[0]["submission"])

    def get_batch_submission(
        self,
        organization_id: str,
        project_id: str,
        batch_job_id: str,
    ) -> BatchPredictionSubmission | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT submission
                    FROM batch_prediction_submissions
                    WHERE project_id = %s AND batch_job_id = %s
                    """,
                    (project_id, batch_job_id),
                )
                rows = cursor.fetchall()
                if not rows:
                    return None
                return BatchPredictionSubmission.model_validate(rows[0]["submission"])

    def list_batch_submissions(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[BatchPredictionSubmission]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT submission
                    FROM batch_prediction_submissions
                    WHERE project_id = %s
                    ORDER BY submitted_at DESC, batch_job_id DESC
                    """,
                    (project_id,),
                )
                return [
                    BatchPredictionSubmission.model_validate(row["submission"])
                    for row in cursor.fetchall()
                ]

    def list_batch_attempt_transitions(
        self,
        organization_id: str,
        project_id: str,
        batch_job_id: str,
    ) -> list[BatchAttemptTransition]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT transition
                    FROM batch_prediction_attempt_transitions
                    WHERE project_id = %s AND batch_job_id = %s
                    ORDER BY attempt_number, sequence
                    """,
                    (project_id, batch_job_id),
                )
                return [
                    BatchAttemptTransition.model_validate(row["transition"])
                    for row in cursor.fetchall()
                ]

    def publish_batch_submission(
        self,
        submission: BatchPredictionSubmission,
        transition: BatchAttemptTransition,
        event: AuditEvent,
    ) -> BatchPredictionSubmission:
        if (
            transition.organization_id != submission.organization_id
            or transition.project_id != submission.project_id
            or transition.batch_job_id != submission.batch_job_id
            or transition.attempt_number != 1
            or transition.sequence != 1
            or transition.state != BatchExecutionState.SUBMITTED
        ):
            raise BatchExecutionConflictError(submission.batch_job_id)
        try:
            with self._connect() as connection:
                with connection.cursor() as cursor:
                    self._set_tenant(cursor, submission.organization_id)
                    cursor.execute(
                        """
                        SELECT manifest_sha256, model_version_id, state
                        FROM model_packages
                        WHERE organization_id = %s AND project_id = %s
                          AND deployment_id = %s
                        """,
                        (
                            submission.organization_id,
                            submission.project_id,
                            submission.deployment_id,
                        ),
                    )
                    locked = cursor.fetchall()
                    if (
                        len(locked) != 1
                        or locked[0]["state"] != "package_validated"
                        or locked[0]["model_version_id"]
                        != submission.model_version_id
                        or locked[0]["manifest_sha256"]
                        != submission.package_manifest_sha256
                    ):
                        raise BatchExecutionConflictError(submission.deployment_id)
                    cursor.execute(
                        """
                        INSERT INTO batch_prediction_submissions (
                            batch_job_id, organization_id, project_id,
                            deployment_id, model_version_id,
                            package_manifest_sha256, input_sha256,
                            submission, submission_sha256, idempotency_key,
                            submitted_at, requested_by, schema_version
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s,
                            %s::jsonb, %s, %s, %s, %s, %s
                        )
                        """,
                        (
                            submission.batch_job_id,
                            submission.organization_id,
                            submission.project_id,
                            submission.deployment_id,
                            submission.model_version_id,
                            submission.package_manifest_sha256,
                            submission.input_artifact.sha256,
                            json.dumps(
                                submission.model_dump(mode="json"), sort_keys=True
                            ),
                            contract_fingerprint(submission),
                            submission.idempotency_key,
                            submission.submitted_at,
                            submission.requested_by,
                            submission.schema_version,
                        ),
                    )
                    self._insert_batch_attempt_transition(cursor, transition)
                    self._insert_audit_event(cursor, event)
        except BatchExecutionConflictError:
            raise
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "23505":
                raise BatchExecutionConflictError(submission.idempotency_key) from exc
            raise
        return submission

    def append_batch_attempt_transition(
        self,
        transition: BatchAttemptTransition,
        event: AuditEvent,
        manifest: BatchPredictionManifest | None = None,
    ) -> BatchAttemptTransition:
        try:
            with self._connect() as connection:
                with connection.cursor() as cursor:
                    self._set_tenant(cursor, transition.organization_id)
                    cursor.execute(
                        """
                        SELECT submission
                        FROM batch_prediction_submissions
                        WHERE organization_id = %s AND project_id = %s
                          AND batch_job_id = %s
                        """,
                        (
                            transition.organization_id,
                            transition.project_id,
                            transition.batch_job_id,
                        ),
                    )
                    submission_rows = cursor.fetchall()
                    if len(submission_rows) != 1:
                        raise BatchExecutionConflictError(transition.batch_job_id)
                    submission = BatchPredictionSubmission.model_validate(
                        submission_rows[0]["submission"]
                    )
                    cursor.execute(
                        """
                        SELECT transition
                        FROM batch_prediction_attempt_transitions
                        WHERE organization_id = %s AND project_id = %s
                          AND batch_job_id = %s
                        ORDER BY attempt_number, sequence
                        """,
                        (
                            transition.organization_id,
                            transition.project_id,
                            transition.batch_job_id,
                        ),
                    )
                    transitions = [
                        BatchAttemptTransition.model_validate(row["transition"])
                        for row in cursor.fetchall()
                    ]
                    retained = next(
                        (
                            item
                            for item in transitions
                            if item.transition_id == transition.transition_id
                        ),
                        None,
                    )
                    if retained is not None:
                        if retained != transition:
                            raise BatchExecutionConflictError(
                                transition.transition_id
                            )
                        return retained
                    build_batch_prediction_job(
                        submission,
                        [*transitions, transition],
                        manifest,
                    )
                    if transition.state == BatchExecutionState.SUCCEEDED:
                        if manifest is None:
                            raise BatchExecutionConflictError("batch result is required")
                        cursor.execute(
                            """
                            SELECT manifest_sha256, model_version_id, state
                            FROM model_packages
                            WHERE organization_id = %s AND project_id = %s
                              AND deployment_id = %s
                            """,
                            (
                                manifest.organization_id,
                                manifest.project_id,
                                manifest.deployment_id,
                            ),
                        )
                        locked = cursor.fetchall()
                        if (
                            len(locked) != 1
                            or locked[0]["state"] != "package_validated"
                            or locked[0]["model_version_id"]
                            != manifest.model_version_id
                            or locked[0]["manifest_sha256"]
                            != manifest.package_manifest_sha256
                            or manifest.input_artifact != submission.input_artifact
                        ):
                            raise BatchExecutionConflictError(manifest.batch_job_id)
                        self._insert_batch_prediction_manifest(cursor, manifest)
                    elif manifest is not None:
                        raise BatchExecutionConflictError("terminal result is not allowed")
                    self._insert_batch_attempt_transition(cursor, transition)
                    self._insert_audit_event(cursor, event)
        except (BatchExecutionConflictError, ValueError) as exc:
            if isinstance(exc, BatchExecutionConflictError):
                raise
            raise BatchExecutionConflictError(transition.transition_id) from exc
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "23505":
                raise BatchExecutionConflictError(transition.transition_id) from exc
            raise
        return transition

    def get_delayed_label_batch_by_key(
        self,
        organization_id: str,
        project_id: str,
        idempotency_key: str,
    ) -> DelayedLabelBatchManifest | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest FROM delayed_label_batches
                    WHERE project_id = %s AND idempotency_key = %s
                    """,
                    (project_id, idempotency_key),
                )
                rows = cursor.fetchall()
                return (
                    DelayedLabelBatchManifest.model_validate(rows[0]["manifest"])
                    if rows
                    else None
                )

    def get_delayed_label_batch(
        self,
        organization_id: str,
        project_id: str,
        label_batch_id: str,
    ) -> DelayedLabelBatchManifest | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest FROM delayed_label_batches
                    WHERE project_id = %s AND label_batch_id = %s
                    """,
                    (project_id, label_batch_id),
                )
                rows = cursor.fetchall()
                return (
                    DelayedLabelBatchManifest.model_validate(rows[0]["manifest"])
                    if rows
                    else None
                )

    def get_delayed_label_batch_for_prediction(
        self,
        organization_id: str,
        project_id: str,
        batch_job_id: str,
    ) -> DelayedLabelBatchManifest | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest FROM delayed_label_batches
                    WHERE project_id = %s AND batch_job_id = %s
                    ORDER BY sequence_number DESC, label_batch_id DESC
                    LIMIT 1
                    """,
                    (project_id, batch_job_id),
                )
                rows = cursor.fetchall()
                return (
                    DelayedLabelBatchManifest.model_validate(rows[0]["manifest"])
                    if rows
                    else None
                )

    def list_delayed_label_batches_for_prediction(
        self,
        organization_id: str,
        project_id: str,
        batch_job_id: str,
    ) -> list[DelayedLabelBatchManifest]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest FROM delayed_label_batches
                    WHERE project_id = %s AND batch_job_id = %s
                    ORDER BY sequence_number, label_batch_id
                    """,
                    (project_id, batch_job_id),
                )
                return [
                    DelayedLabelBatchManifest.model_validate(row["manifest"])
                    for row in cursor.fetchall()
                ]

    def list_delayed_label_batches(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[DelayedLabelBatchManifest]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest FROM delayed_label_batches
                    WHERE project_id = %s
                    ORDER BY received_at DESC, label_batch_id DESC
                    """,
                    (project_id,),
                )
                return [
                    DelayedLabelBatchManifest.model_validate(row["manifest"])
                    for row in cursor.fetchall()
                ]

    def publish_delayed_label_batch(
        self,
        manifest: DelayedLabelBatchManifest,
        event: AuditEvent,
        prediction_membership_sha256s: tuple[str, ...],
    ) -> DelayedLabelBatchManifest:
        if (
            len(prediction_membership_sha256s) != manifest.row_count
            or len(set(prediction_membership_sha256s)) != manifest.row_count
        ):
            raise DelayedLabelConflictError(manifest.label_batch_id)
        try:
            with self._connect() as connection:
                with connection.cursor() as cursor:
                    self._set_tenant(cursor, manifest.organization_id)
                    cursor.execute(
                        """
                        SELECT pg_advisory_xact_lock(
                            hashtextextended(%s, 0)
                        )
                        """,
                        (
                            "delayed-labels:"
                            f"{manifest.organization_id}:"
                            f"{manifest.project_id}:"
                            f"{manifest.batch_job_id}",
                        ),
                    )
                    cursor.execute(
                        """
                        SELECT manifest FROM delayed_label_batches
                        WHERE organization_id = %s AND project_id = %s
                          AND (
                              label_batch_id = %s OR idempotency_key = %s
                          )
                        """,
                        (
                            manifest.organization_id,
                            manifest.project_id,
                            manifest.label_batch_id,
                            manifest.idempotency_key,
                        ),
                    )
                    existing_rows = cursor.fetchall()
                    if existing_rows:
                        existing = DelayedLabelBatchManifest.model_validate(
                            existing_rows[0]["manifest"]
                        )
                        if existing != manifest:
                            raise DelayedLabelConflictError(manifest.label_batch_id)
                        return existing
                    cursor.execute(
                        """
                        SELECT manifest_sha256, output_sha256
                        FROM batch_prediction_jobs
                        WHERE organization_id = %s AND project_id = %s
                          AND batch_job_id = %s
                        """,
                        (
                            manifest.organization_id,
                            manifest.project_id,
                            manifest.batch_job_id,
                        ),
                    )
                    rows = cursor.fetchall()
                    if (
                        len(rows) != 1
                        or rows[0]["manifest_sha256"]
                        != manifest.prediction_manifest_sha256
                        or rows[0]["output_sha256"]
                        != manifest.prediction_output_sha256
                    ):
                        raise DelayedLabelConflictError(manifest.batch_job_id)
                    cursor.execute(
                        """
                        SELECT manifest FROM delayed_label_batches
                        WHERE organization_id = %s AND project_id = %s
                          AND batch_job_id = %s
                        ORDER BY sequence_number, label_batch_id
                        """,
                        (
                            manifest.organization_id,
                            manifest.project_id,
                            manifest.batch_job_id,
                        ),
                    )
                    prior = [
                        DelayedLabelBatchManifest.model_validate(row["manifest"])
                        for row in cursor.fetchall()
                    ]
                    previous = prior[-1] if prior else None
                    expected_cumulative_count = (
                        sum(item.row_count for item in prior) + manifest.row_count
                    )
                    if (
                        manifest.sequence_number != len(prior) + 1
                        or manifest.previous_label_batch_id
                        != (previous.label_batch_id if previous is not None else None)
                        or manifest.previous_label_manifest_sha256
                        != (
                            contract_fingerprint(previous)
                            if previous is not None
                            else None
                        )
                        or manifest.cumulative_coverage is None
                        or manifest.cumulative_coverage.labeled_count
                        != expected_cumulative_count
                    ):
                        raise DelayedLabelConflictError(manifest.label_batch_id)
                    cursor.execute(
                        """
                        INSERT INTO delayed_label_batches (
                            label_batch_id, organization_id, project_id,
                            batch_job_id, deployment_id, model_version_id,
                            prediction_manifest_sha256, label_artifact_sha256,
                            manifest, manifest_sha256, idempotency_key,
                            received_at, requested_by, created_by, schema_version,
                            sequence_number, previous_label_batch_id,
                            previous_label_manifest_sha256
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s,
                            %s::jsonb, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s
                        )
                        """,
                        (
                            manifest.label_batch_id,
                            manifest.organization_id,
                            manifest.project_id,
                            manifest.batch_job_id,
                            manifest.deployment_id,
                            manifest.model_version_id,
                            manifest.prediction_manifest_sha256,
                            manifest.label_artifact.sha256,
                            json.dumps(manifest.model_dump(mode="json"), sort_keys=True),
                            contract_fingerprint(manifest),
                            manifest.idempotency_key,
                            manifest.received_at,
                            manifest.requested_by,
                            manifest.created_by,
                            manifest.schema_version,
                            manifest.sequence_number,
                            manifest.previous_label_batch_id,
                            manifest.previous_label_manifest_sha256,
                        ),
                    )
                    cursor.execute(
                        """
                        INSERT INTO delayed_label_memberships (
                            organization_id, project_id, batch_job_id,
                            label_batch_id, prediction_membership_sha256
                        )
                        SELECT %s, %s, %s, %s, membership
                        FROM unnest(%s::text[]) AS membership
                        """,
                        (
                            manifest.organization_id,
                            manifest.project_id,
                            manifest.batch_job_id,
                            manifest.label_batch_id,
                            list(prediction_membership_sha256s),
                        ),
                    )
                    self._insert_audit_event(cursor, event)
        except DelayedLabelConflictError:
            raise
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "23505":
                raise DelayedLabelConflictError(manifest.label_batch_id) from exc
            raise
        return manifest

    def register_artifact_orphans(
        self,
        candidates: tuple[ArtifactOrphanCandidate, ...],
        events: tuple[AuditEvent, ...],
    ) -> tuple[ArtifactOrphanCandidate, ...]:
        if not candidates or len(candidates) != len(events):
            raise ValueError("artifact orphan candidates and events must align")
        try:
            with self._connect() as connection:
                with connection.cursor() as cursor:
                    self._set_tenant(cursor, candidates[0].organization_id)
                    for candidate, event in zip(candidates, events, strict=True):
                        if (
                            candidate.organization_id
                            != candidates[0].organization_id
                            or event.organization_id != candidate.organization_id
                            or event.resource_id != candidate.orphan_id
                        ):
                            raise ArtifactOrphanConflictError(candidate.orphan_id)
                        cursor.execute(
                            """
                            SELECT candidate FROM artifact_orphan_candidates
                            WHERE organization_id = %s AND project_id = %s
                              AND (orphan_id = %s OR artifact_uri = %s)
                            """,
                            (
                                candidate.organization_id,
                                candidate.project_id,
                                candidate.orphan_id,
                                candidate.artifact_uri,
                            ),
                        )
                        rows = cursor.fetchall()
                        if rows:
                            existing = ArtifactOrphanCandidate.model_validate(
                                rows[0]["candidate"]
                            )
                            if existing != candidate:
                                raise ArtifactOrphanConflictError(
                                    candidate.orphan_id
                                )
                            continue
                        cursor.execute(
                            """
                            INSERT INTO artifact_orphan_candidates (
                                orphan_id, organization_id, project_id,
                                artifact_uri, artifact_sha256, byte_size,
                                reason, source_resource_type,
                                source_resource_id, discovered_at, delete_after,
                                candidate, candidate_sha256, created_by,
                                schema_version
                            ) VALUES (
                                %s, %s, %s, %s, %s, %s, %s, %s, %s,
                                %s, %s, %s::jsonb, %s, %s, %s
                            )
                            """,
                            (
                                candidate.orphan_id,
                                candidate.organization_id,
                                candidate.project_id,
                                candidate.artifact_uri,
                                candidate.artifact_sha256,
                                candidate.byte_size,
                                candidate.reason.value,
                                candidate.source_resource_type,
                                candidate.source_resource_id,
                                candidate.discovered_at,
                                candidate.delete_after,
                                json.dumps(
                                    candidate.model_dump(mode="json"),
                                    sort_keys=True,
                                ),
                                contract_fingerprint(candidate),
                                candidate.created_by,
                                candidate.schema_version,
                            ),
                        )
                        self._insert_audit_event(cursor, event)
        except ArtifactOrphanConflictError:
            raise
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "23505":
                raise ArtifactOrphanConflictError(candidates[0].orphan_id) from exc
            raise
        return candidates

    def list_eligible_artifact_orphans(
        self,
        organization_id: str,
        project_id: str,
        *,
        delete_before: datetime,
        limit: int,
    ) -> list[ArtifactOrphanCandidate]:
        if limit < 1 or limit > 1000:
            raise ValueError("artifact orphan sweep limit is invalid")
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT candidate FROM artifact_orphan_candidates AS candidate
                    LEFT JOIN artifact_orphan_resolutions AS resolution
                      ON resolution.organization_id = candidate.organization_id
                     AND resolution.orphan_id = candidate.orphan_id
                    WHERE candidate.organization_id = %s
                      AND candidate.project_id = %s
                      AND candidate.delete_after <= %s
                      AND resolution.orphan_id IS NULL
                    ORDER BY candidate.delete_after, candidate.orphan_id
                    LIMIT %s
                    """,
                    (organization_id, project_id, delete_before, limit),
                )
                return [
                    ArtifactOrphanCandidate.model_validate(row["candidate"])
                    for row in cursor.fetchall()
                ]

    def artifact_reference_exists(
        self, candidate: ArtifactOrphanCandidate
    ) -> bool:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, candidate.organization_id)
                cursor.execute(
                    """
                    SELECT 1 FROM delayed_label_batches
                    WHERE organization_id = %s AND project_id = %s
                      AND (
                        manifest -> 'label_artifact' ->> 'uri' = %s
                        OR manifest ->> 'manifest_uri' = %s
                      )
                    LIMIT 1
                    """,
                    (
                        candidate.organization_id,
                        candidate.project_id,
                        candidate.artifact_uri,
                        candidate.artifact_uri,
                    ),
                )
                return bool(cursor.fetchall())

    def resolve_artifact_orphan(
        self,
        resolution: ArtifactOrphanResolution,
        event: AuditEvent,
    ) -> ArtifactOrphanResolution:
        try:
            with self._connect() as connection:
                with connection.cursor() as cursor:
                    self._set_tenant(cursor, resolution.organization_id)
                    cursor.execute(
                        """
                        SELECT candidate_sha256 FROM artifact_orphan_candidates
                        WHERE organization_id = %s AND project_id = %s
                          AND orphan_id = %s
                        """,
                        (
                            resolution.organization_id,
                            resolution.project_id,
                            resolution.orphan_id,
                        ),
                    )
                    candidates = cursor.fetchall()
                    if (
                        len(candidates) != 1
                        or candidates[0]["candidate_sha256"]
                        != resolution.candidate_sha256
                        or event.organization_id != resolution.organization_id
                        or event.resource_id != resolution.resolution_id
                    ):
                        raise ArtifactOrphanConflictError(resolution.orphan_id)
                    cursor.execute(
                        """
                        SELECT resolution FROM artifact_orphan_resolutions
                        WHERE organization_id = %s AND orphan_id = %s
                        """,
                        (resolution.organization_id, resolution.orphan_id),
                    )
                    rows = cursor.fetchall()
                    if rows:
                        existing = ArtifactOrphanResolution.model_validate(
                            rows[0]["resolution"]
                        )
                        if existing != resolution:
                            raise ArtifactOrphanConflictError(
                                resolution.orphan_id
                            )
                        return existing
                    cursor.execute(
                        """
                        INSERT INTO artifact_orphan_resolutions (
                            resolution_id, orphan_id, organization_id,
                            project_id, outcome, artifact_deleted,
                            resolution, resolution_sha256, resolved_at,
                            created_by, schema_version
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s,
                            %s::jsonb, %s, %s, %s, %s
                        )
                        """,
                        (
                            resolution.resolution_id,
                            resolution.orphan_id,
                            resolution.organization_id,
                            resolution.project_id,
                            resolution.outcome.value,
                            resolution.artifact_deleted,
                            json.dumps(
                                resolution.model_dump(mode="json"),
                                sort_keys=True,
                            ),
                            contract_fingerprint(resolution),
                            resolution.resolved_at,
                            resolution.created_by,
                            resolution.schema_version,
                        ),
                    )
                    self._insert_audit_event(cursor, event)
        except ArtifactOrphanConflictError:
            raise
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "23505":
                raise ArtifactOrphanConflictError(resolution.orphan_id) from exc
            raise
        return resolution

    def get_monitoring_report_by_key(
        self,
        organization_id: str,
        project_id: str,
        idempotency_key: str,
    ) -> MonitoringReportManifest | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest FROM monitoring_reports
                    WHERE project_id = %s AND idempotency_key = %s
                    """,
                    (project_id, idempotency_key),
                )
                rows = cursor.fetchall()
                return (
                    MonitoringReportManifest.model_validate(rows[0]["manifest"])
                    if rows
                    else None
                )

    def get_monitoring_report(
        self,
        organization_id: str,
        project_id: str,
        monitoring_report_id: str,
    ) -> MonitoringReportManifest | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest FROM monitoring_reports
                    WHERE project_id = %s AND monitoring_report_id = %s
                    """,
                    (project_id, monitoring_report_id),
                )
                rows = cursor.fetchall()
                return (
                    MonitoringReportManifest.model_validate(rows[0]["manifest"])
                    if rows
                    else None
                )

    def list_monitoring_reports(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[MonitoringReportManifest]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest FROM monitoring_reports
                    WHERE project_id = %s
                    ORDER BY created_at DESC, monitoring_report_id DESC
                    """,
                    (project_id,),
                )
                return [
                    MonitoringReportManifest.model_validate(row["manifest"])
                    for row in cursor.fetchall()
                ]

    def publish_monitoring_report(
        self,
        manifest: MonitoringReportManifest,
        event: AuditEvent,
    ) -> MonitoringReportManifest:
        try:
            with self._connect() as connection:
                with connection.cursor() as cursor:
                    self._set_tenant(cursor, manifest.organization_id)
                    cursor.execute(
                        """
                        SELECT label_batch_id, manifest_sha256, batch_job_id
                        FROM delayed_label_batches
                        WHERE organization_id = %s AND project_id = %s
                          AND label_batch_id = ANY(%s::text[])
                        """,
                        (
                            manifest.organization_id,
                            manifest.project_id,
                            manifest.label_batch_ids or [manifest.label_batch_id],
                        ),
                    )
                    rows = cursor.fetchall()
                    retained = {
                        row["label_batch_id"]: row for row in rows
                    }
                    expected_chain = dict(
                        zip(
                            manifest.label_batch_ids or [manifest.label_batch_id],
                            manifest.label_manifest_sha256s
                            or [manifest.label_manifest_sha256],
                            strict=True,
                        )
                    )
                    if (
                        retained.keys() != expected_chain.keys()
                        or any(
                            retained[label_batch_id]["manifest_sha256"]
                            != fingerprint
                            or retained[label_batch_id]["batch_job_id"]
                            != manifest.batch_job_id
                            for label_batch_id, fingerprint in expected_chain.items()
                        )
                    ):
                        raise MonitoringReportConflictError(manifest.label_batch_id)
                    cursor.execute(
                        """
                        INSERT INTO monitoring_reports (
                            monitoring_report_id, organization_id, project_id,
                            label_batch_id, batch_job_id, deployment_id,
                            model_version_id, label_manifest_sha256,
                            engine_snapshot_sha256, manifest, manifest_sha256,
                            idempotency_key, created_at, requested_by,
                            created_by, schema_version
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s::jsonb, %s, %s, %s, %s, %s, %s
                        )
                        """,
                        (
                            manifest.monitoring_report_id,
                            manifest.organization_id,
                            manifest.project_id,
                            manifest.label_batch_id,
                            manifest.batch_job_id,
                            manifest.deployment_id,
                            manifest.model_version_id,
                            manifest.label_manifest_sha256,
                            manifest.engine_snapshot.sha256,
                            json.dumps(manifest.model_dump(mode="json"), sort_keys=True),
                            contract_fingerprint(manifest),
                            manifest.idempotency_key,
                            manifest.created_at,
                            manifest.requested_by,
                            manifest.created_by,
                            manifest.schema_version,
                        ),
                    )
                    self._insert_audit_event(cursor, event)
        except MonitoringReportConflictError:
            raise
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "23505":
                raise MonitoringReportConflictError(
                    manifest.monitoring_report_id
                ) from exc
            raise
        return manifest

    def get_monitoring_alert_evaluation_by_key(
        self,
        organization_id: str,
        project_id: str,
        idempotency_key: str,
    ) -> MonitoringAlertEvaluationManifest | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest FROM monitoring_alert_evaluations
                    WHERE project_id = %s AND idempotency_key = %s
                    """,
                    (project_id, idempotency_key),
                )
                rows = cursor.fetchall()
                return (
                    MonitoringAlertEvaluationManifest.model_validate(
                        rows[0]["manifest"]
                    )
                    if rows
                    else None
                )

    def get_monitoring_alert_evaluation(
        self,
        organization_id: str,
        project_id: str,
        evaluation_id: str,
    ) -> MonitoringAlertEvaluationManifest | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest FROM monitoring_alert_evaluations
                    WHERE project_id = %s AND evaluation_id = %s
                    """,
                    (project_id, evaluation_id),
                )
                rows = cursor.fetchall()
                return (
                    MonitoringAlertEvaluationManifest.model_validate(
                        rows[0]["manifest"]
                    )
                    if rows
                    else None
                )

    def get_monitoring_alert_evaluation_by_proposal(
        self,
        organization_id: str,
        project_id: str,
        proposal_id: str,
    ) -> MonitoringAlertEvaluationManifest | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest FROM monitoring_alert_evaluations
                    WHERE project_id = %s AND proposal_id = %s
                    """,
                    (project_id, proposal_id),
                )
                rows = cursor.fetchall()
                return (
                    MonitoringAlertEvaluationManifest.model_validate(
                        rows[0]["manifest"]
                    )
                    if rows
                    else None
                )

    def list_monitoring_alert_evaluations(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[MonitoringAlertEvaluationManifest]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest FROM monitoring_alert_evaluations
                    WHERE project_id = %s
                    ORDER BY evaluated_at DESC, evaluation_id DESC
                    """,
                    (project_id,),
                )
                return [
                    MonitoringAlertEvaluationManifest.model_validate(row["manifest"])
                    for row in cursor.fetchall()
                ]

    def publish_monitoring_alert_evaluation(
        self,
        manifest: MonitoringAlertEvaluationManifest,
        events: list[AuditEvent],
    ) -> MonitoringAlertEvaluationManifest:
        try:
            with self._connect() as connection:
                with connection.cursor() as cursor:
                    self._set_tenant(cursor, manifest.organization_id)
                    cursor.execute(
                        """
                        SELECT mr.manifest_sha256, pd.plan_sha256
                        FROM monitoring_reports AS mr
                        JOIN prediction_designs AS pd
                          ON pd.plan_id = %s
                         AND pd.organization_id = mr.organization_id
                         AND pd.project_id = mr.project_id
                        WHERE mr.project_id = %s
                          AND mr.monitoring_report_id = %s
                        """,
                        (
                            manifest.plan_id,
                            manifest.project_id,
                            manifest.monitoring_report_id,
                        ),
                    )
                    rows = cursor.fetchall()
                    if (
                        not rows
                        or rows[0]["manifest_sha256"]
                        != manifest.monitoring_report_sha256
                        or rows[0]["plan_sha256"] != manifest.plan_sha256
                    ):
                        raise MonitoringAlertConflictError(manifest.evaluation_id)
                    proposal = manifest.retraining_proposal
                    if proposal is not None:
                        approval = proposal.approval_request
                        cursor.execute(
                            """
                            INSERT INTO approval_requests (
                                id, organization_id, project_id, kind,
                                subject_type, subject_id, request_fingerprint,
                                evidence, policy_snapshot, requested_by,
                                requested_at, expires_at, correlation_id,
                                idempotency_key, schema_version
                            ) VALUES (
                                %s, %s, %s, %s, %s, %s, %s,
                                %s::jsonb, %s::jsonb, %s, %s, %s,
                                %s, %s, %s
                            )
                            """,
                            (
                                approval.approval_id,
                                approval.organization_id,
                                approval.project_id,
                                approval.kind,
                                approval.subject.resource_type,
                                approval.subject.resource_id,
                                proposal.approval_request_sha256,
                                json.dumps(
                                    [
                                        item.model_dump(mode="json")
                                        for item in approval.evidence
                                    ],
                                    sort_keys=True,
                                ),
                                json.dumps(
                                    approval.policy.model_dump(mode="json"),
                                    sort_keys=True,
                                ),
                                approval.requested_by,
                                approval.requested_at,
                                approval.expires_at,
                                approval.correlation_id,
                                approval.idempotency_key,
                                approval.schema_version,
                            ),
                        )
                    cursor.execute(
                        """
                        INSERT INTO monitoring_alert_evaluations (
                            evaluation_id, organization_id, project_id,
                            monitoring_report_id, plan_id, deployment_id,
                            model_version_id, proposal_id, approval_id,
                            monitoring_report_sha256, plan_sha256, manifest,
                            manifest_sha256, idempotency_key, evaluated_at,
                            requested_by, created_by, schema_version
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s::jsonb, %s, %s, %s, %s, %s, %s
                        )
                        """,
                        (
                            manifest.evaluation_id,
                            manifest.organization_id,
                            manifest.project_id,
                            manifest.monitoring_report_id,
                            manifest.plan_id,
                            manifest.deployment_id,
                            manifest.model_version_id,
                            proposal.proposal_id if proposal is not None else None,
                            (
                                proposal.approval_request.approval_id
                                if proposal is not None
                                else None
                            ),
                            manifest.monitoring_report_sha256,
                            manifest.plan_sha256,
                            json.dumps(manifest.model_dump(mode="json"), sort_keys=True),
                            contract_fingerprint(manifest),
                            manifest.idempotency_key,
                            manifest.evaluated_at,
                            manifest.requested_by,
                            manifest.created_by,
                            manifest.schema_version,
                        ),
                    )
                    for event in events:
                        self._insert_audit_event(cursor, event)
        except MonitoringAlertConflictError:
            raise
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "23505":
                raise MonitoringAlertConflictError(manifest.evaluation_id) from exc
            raise
        return manifest

    def get_retraining_comparison_by_key(
        self,
        organization_id: str,
        project_id: str,
        idempotency_key: str,
    ) -> RetrainingCandidateComparisonManifest | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest FROM retraining_candidate_comparisons
                    WHERE project_id = %s AND idempotency_key = %s
                    """,
                    (project_id, idempotency_key),
                )
                rows = cursor.fetchall()
                return (
                    RetrainingCandidateComparisonManifest.model_validate(
                        rows[0]["manifest"]
                    )
                    if rows
                    else None
                )

    def get_retraining_comparison(
        self,
        organization_id: str,
        project_id: str,
        comparison_id: str,
    ) -> RetrainingCandidateComparisonManifest | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest FROM retraining_candidate_comparisons
                    WHERE project_id = %s AND comparison_id = %s
                    """,
                    (project_id, comparison_id),
                )
                rows = cursor.fetchall()
                return (
                    RetrainingCandidateComparisonManifest.model_validate(
                        rows[0]["manifest"]
                    )
                    if rows
                    else None
                )

    def get_retraining_comparison_by_proposal(
        self,
        organization_id: str,
        project_id: str,
        proposal_id: str,
    ) -> RetrainingCandidateComparisonManifest | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest FROM retraining_candidate_comparisons
                    WHERE project_id = %s AND proposal_id = %s
                    """,
                    (project_id, proposal_id),
                )
                rows = cursor.fetchall()
                return (
                    RetrainingCandidateComparisonManifest.model_validate(
                        rows[0]["manifest"]
                    )
                    if rows
                    else None
                )

    def list_retraining_comparisons(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[RetrainingCandidateComparisonManifest]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest FROM retraining_candidate_comparisons
                    WHERE project_id = %s
                    ORDER BY created_at DESC, comparison_id DESC
                    """,
                    (project_id,),
                )
                return [
                    RetrainingCandidateComparisonManifest.model_validate(
                        row["manifest"]
                    )
                    for row in cursor.fetchall()
                ]

    def publish_retraining_comparison(
        self,
        manifest: RetrainingCandidateComparisonManifest,
        events: list[AuditEvent],
    ) -> RetrainingCandidateComparisonManifest:
        authorization = manifest.authorization
        try:
            with self._connect() as connection:
                with connection.cursor() as cursor:
                    self._set_tenant(cursor, manifest.organization_id)
                    cursor.execute(
                        """
                        SELECT mae.manifest AS evaluation_manifest,
                               mr.manifest_sha256 AS report_sha256,
                               pd.plan_sha256,
                               pds.manifest_sha256 AS prepared_sha256,
                               bpj.manifest_sha256 AS prediction_sha256,
                               mp.manifest_sha256 AS package_sha256
                        FROM monitoring_alert_evaluations AS mae
                        JOIN monitoring_reports AS mr
                          ON mr.monitoring_report_id = %s
                         AND mr.organization_id = mae.organization_id
                         AND mr.project_id = mae.project_id
                        JOIN prediction_designs AS pd
                          ON pd.plan_id = %s
                         AND pd.organization_id = mae.organization_id
                         AND pd.project_id = mae.project_id
                        JOIN prepared_datasets AS pds
                          ON pds.preparation_run_id = %s
                         AND pds.organization_id = mae.organization_id
                         AND pds.project_id = mae.project_id
                        JOIN batch_prediction_jobs AS bpj
                          ON bpj.batch_job_id = %s
                         AND bpj.organization_id = mae.organization_id
                         AND bpj.project_id = mae.project_id
                        JOIN model_packages AS mp
                          ON mp.deployment_id = %s
                         AND mp.organization_id = mae.organization_id
                         AND mp.project_id = mae.project_id
                        WHERE mae.project_id = %s AND mae.proposal_id = %s
                        """,
                        (
                            manifest.comparison_window_id,
                            manifest.plan_id,
                            manifest.preparation_run_id,
                            authorization.prediction_batch_job_id,
                            manifest.incumbent_deployment_id,
                            manifest.project_id,
                            manifest.proposal_id,
                        ),
                    )
                    rows = cursor.fetchall()
                    if not rows:
                        raise RetrainingComparisonConflictError(
                            manifest.comparison_id
                        )
                    row = rows[0]
                    evaluation = MonitoringAlertEvaluationManifest.model_validate(
                        row["evaluation_manifest"]
                    )
                    proposal = evaluation.retraining_proposal
                    if (
                        proposal is None
                        or contract_fingerprint(proposal)
                        != authorization.proposal_sha256
                        or row["report_sha256"]
                        != manifest.comparison_window_sha256
                        or row["plan_sha256"] != manifest.plan_sha256
                        or row["prepared_sha256"]
                        != manifest.prepared_manifest_sha256
                        or row["prediction_sha256"]
                        != manifest.prediction_manifest_sha256
                        or row["package_sha256"]
                        != manifest.incumbent_package_sha256
                        or any(
                            event.organization_id != manifest.organization_id
                            for event in events
                        )
                    ):
                        raise RetrainingComparisonConflictError(
                            manifest.comparison_id
                        )
                    cursor.execute(
                        """
                        INSERT INTO retraining_candidate_comparisons (
                            comparison_id, authorization_id, challenger_id,
                            execution_run_id, organization_id, project_id,
                            proposal_id, monitoring_report_id, plan_id,
                            preparation_run_id, prediction_batch_job_id,
                            incumbent_deployment_id, incumbent_model_version_id,
                            outcome, authorization_manifest, authorization_sha256,
                            manifest, manifest_sha256, idempotency_key,
                            authorized_at, created_at, requested_by,
                            created_by, schema_version
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s,
                            %s::jsonb, %s, %s::jsonb, %s, %s,
                            %s, %s, %s, %s, %s
                        )
                        """,
                        (
                            manifest.comparison_id,
                            authorization.authorization_id,
                            manifest.challenger_id,
                            manifest.execution_run_id,
                            manifest.organization_id,
                            manifest.project_id,
                            manifest.proposal_id,
                            manifest.comparison_window_id,
                            manifest.plan_id,
                            manifest.preparation_run_id,
                            authorization.prediction_batch_job_id,
                            manifest.incumbent_deployment_id,
                            manifest.incumbent_model_version_id,
                            manifest.outcome,
                            json.dumps(
                                authorization.model_dump(mode="json"),
                                sort_keys=True,
                            ),
                            manifest.authorization_sha256,
                            json.dumps(
                                manifest.model_dump(mode="json"),
                                sort_keys=True,
                            ),
                            contract_fingerprint(manifest),
                            authorization.idempotency_key,
                            manifest.authorized_at,
                            manifest.created_at,
                            authorization.requested_by,
                            manifest.created_by,
                            manifest.schema_version,
                        ),
                    )
                    for event in events:
                        self._insert_audit_event(cursor, event)
        except RetrainingComparisonConflictError:
            raise
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "23505":
                raise RetrainingComparisonConflictError(
                    manifest.comparison_id
                ) from exc
            raise
        return manifest

    def get_retrained_candidate_by_key(
        self,
        organization_id: str,
        project_id: str,
        idempotency_key: str,
    ) -> RetrainedChallengerCandidate | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest FROM retrained_challenger_candidates
                    WHERE project_id = %s AND idempotency_key = %s
                    """,
                    (project_id, idempotency_key),
                )
                rows = cursor.fetchall()
                return (
                    RetrainedChallengerCandidate.model_validate(rows[0]["manifest"])
                    if rows
                    else None
                )

    def get_retrained_candidate_by_comparison(
        self,
        organization_id: str,
        project_id: str,
        comparison_id: str,
    ) -> RetrainedChallengerCandidate | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest FROM retrained_challenger_candidates
                    WHERE project_id = %s AND comparison_id = %s
                    """,
                    (project_id, comparison_id),
                )
                rows = cursor.fetchall()
                return (
                    RetrainedChallengerCandidate.model_validate(rows[0]["manifest"])
                    if rows
                    else None
                )

    def get_retrained_candidate_acceptance_transition(
        self,
        organization_id: str,
        project_id: str,
        model_version_id: str,
    ) -> RetrainedCandidateAcceptanceTransition | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT transition
                    FROM retrained_candidate_acceptance_transitions
                    WHERE project_id = %s AND model_version_id = %s
                    """,
                    (project_id, model_version_id),
                )
                rows = cursor.fetchall()
                return (
                    RetrainedCandidateAcceptanceTransition.model_validate(
                        rows[0]["transition"]
                    )
                    if rows
                    else None
                )

    def publish_retrained_candidate(
        self,
        candidate: RetrainedChallengerCandidate,
        events: list[AuditEvent],
    ) -> RetrainedChallengerCandidate:
        approval = candidate.approval_request
        try:
            with self._connect() as connection:
                with connection.cursor() as cursor:
                    self._set_tenant(cursor, candidate.organization_id)
                    cursor.execute(
                        """
                        SELECT manifest
                        FROM retraining_candidate_comparisons
                        WHERE project_id = %s AND comparison_id = %s
                        """,
                        (candidate.project_id, candidate.comparison_id),
                    )
                    rows = cursor.fetchall()
                    if (
                        len(rows) != 1
                        or RetrainingCandidateComparisonManifest.model_validate(
                            rows[0]["manifest"]
                        )
                        != candidate.comparison
                        or any(
                            event.organization_id != candidate.organization_id
                            for event in events
                        )
                    ):
                        raise RetrainedCandidateConflictError(candidate.candidate_id)
                    cursor.execute(
                        """
                        INSERT INTO model_versions (
                            id, organization_id, project_id, state,
                            model_manifest_sha256, created_at, created_by,
                            schema_version
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            candidate.model_version_id,
                            candidate.organization_id,
                            candidate.project_id,
                            candidate.model_state,
                            contract_fingerprint(candidate),
                            candidate.created_at,
                            candidate.created_by,
                            candidate.schema_version,
                        ),
                    )
                    cursor.execute(
                        """
                        INSERT INTO approval_requests (
                            id, organization_id, project_id, kind,
                            subject_type, subject_id, request_fingerprint,
                            evidence, policy_snapshot, requested_by,
                            requested_at, expires_at, correlation_id,
                            idempotency_key, schema_version
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s,
                            %s::jsonb, %s::jsonb, %s, %s, %s, %s, %s, %s
                        )
                        """,
                        (
                            approval.approval_id,
                            approval.organization_id,
                            approval.project_id,
                            approval.kind,
                            approval.subject.resource_type,
                            approval.subject.resource_id,
                            candidate.approval_request_sha256,
                            json.dumps(
                                [item.model_dump(mode="json") for item in approval.evidence],
                                sort_keys=True,
                            ),
                            json.dumps(
                                approval.policy.model_dump(mode="json"), sort_keys=True
                            ),
                            approval.requested_by,
                            approval.requested_at,
                            approval.expires_at,
                            approval.correlation_id,
                            approval.idempotency_key,
                            approval.schema_version,
                        ),
                    )
                    cursor.execute(
                        """
                        INSERT INTO retrained_challenger_candidates (
                            candidate_id, organization_id, project_id,
                            comparison_id, challenger_id, proposal_id,
                            model_version_id, approval_id, manifest,
                            manifest_sha256, comparison_sha256,
                            model_artifact_sha256, idempotency_key,
                            requested_at, requested_by, created_at, created_by,
                            schema_version
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s,
                            %s::jsonb, %s, %s, %s, %s, %s, %s, %s, %s, %s
                        )
                        """,
                        (
                            candidate.candidate_id,
                            candidate.organization_id,
                            candidate.project_id,
                            candidate.comparison_id,
                            candidate.challenger_id,
                            candidate.proposal_id,
                            candidate.model_version_id,
                            approval.approval_id,
                            json.dumps(candidate.model_dump(mode="json"), sort_keys=True),
                            contract_fingerprint(candidate),
                            candidate.comparison_sha256,
                            candidate.model_artifact.sha256,
                            candidate.idempotency_key,
                            candidate.requested_at,
                            candidate.requested_by,
                            candidate.created_at,
                            candidate.created_by,
                            candidate.schema_version,
                        ),
                    )
                    for event in events:
                        self._insert_audit_event(cursor, event)
        except RetrainedCandidateConflictError:
            raise
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "23505":
                raise RetrainedCandidateConflictError(candidate.candidate_id) from exc
            raise
        return candidate

    def append_retrained_candidate_acceptance_decision(
        self,
        decision: ApprovalDecision,
        decision_event: AuditEvent,
        transition: RetrainedCandidateAcceptanceTransition | None,
        transition_event: AuditEvent | None,
    ) -> ApprovalDecision:
        if (transition is None) != (transition_event is None):
            raise ValueError("transition evidence and audit event must be supplied together")
        try:
            with self._connect() as connection:
                with connection.cursor() as cursor:
                    self._set_tenant(cursor, decision.organization_id)
                    cursor.execute(
                        """
                        SELECT mv.id AS model_version_id, mv.state
                        FROM model_versions AS mv
                        JOIN retrained_challenger_candidates AS rcc
                          ON rcc.model_version_id = mv.id
                         AND rcc.organization_id = mv.organization_id
                        WHERE rcc.organization_id = %s AND rcc.project_id = %s
                          AND rcc.approval_id = %s
                        FOR UPDATE OF mv
                        """,
                        (
                            decision.organization_id,
                            decision.project_id,
                            decision.approval_id,
                        ),
                    )
                    rows = cursor.fetchall()
                    if len(rows) != 1 or rows[0]["state"] != "candidate":
                        raise RetrainedCandidateConflictError(decision.approval_id)
                    cursor.execute(
                        """
                        INSERT INTO approval_decisions (
                            id, approval_id, organization_id, project_id,
                            decision, decided_by, actor_roles, decided_at,
                            rationale, request_fingerprint, correlation_id,
                            schema_version
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s
                        )
                        """,
                        (
                            decision.decision_id,
                            decision.approval_id,
                            decision.organization_id,
                            decision.project_id,
                            decision.decision,
                            decision.decided_by,
                            list(decision.actor_roles),
                            decision.decided_at,
                            decision.rationale,
                            decision.request_fingerprint,
                            decision.correlation_id,
                            decision.schema_version,
                        ),
                    )
                    self._insert_audit_event(cursor, decision_event)
                    if transition is not None:
                        assert transition_event is not None
                        if transition.model_version_id != rows[0]["model_version_id"]:
                            raise RetrainedCandidateConflictError(
                                transition.model_version_id
                            )
                        cursor.execute(
                            """
                            UPDATE model_versions SET state = %s
                            WHERE organization_id = %s AND project_id = %s
                              AND id = %s AND state = 'candidate'
                            """,
                            (
                                transition.to_state,
                                transition.organization_id,
                                transition.project_id,
                                transition.model_version_id,
                            ),
                        )
                        cursor.execute(
                            """
                            INSERT INTO retrained_candidate_acceptance_transitions (
                                transition_id, organization_id, project_id,
                                candidate_id, comparison_id, model_version_id,
                                approval_id, candidate_manifest_sha256,
                                comparison_sha256, approval_request_sha256,
                                action, from_state, to_state,
                                triggering_decision_id, qualifying_decision_ids,
                                transitioned_at, transitioned_by, correlation_id,
                                transition, transition_sha256, schema_version
                            ) VALUES (
                                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                                %s, %s, %s, %s, %s, %s, %s, %s,
                                %s::jsonb, %s, %s
                            )
                            """,
                            (
                                transition.transition_id,
                                transition.organization_id,
                                transition.project_id,
                                transition.candidate_id,
                                transition.comparison_id,
                                transition.model_version_id,
                                transition.approval_id,
                                transition.candidate_manifest_sha256,
                                transition.comparison_sha256,
                                transition.approval_request_sha256,
                                transition.action,
                                transition.from_state,
                                transition.to_state,
                                transition.triggering_decision_id,
                                transition.approval_evaluation.qualifying_decision_ids,
                                transition.transitioned_at,
                                transition.transitioned_by,
                                transition.correlation_id,
                                json.dumps(
                                    transition.model_dump(mode="json"), sort_keys=True
                                ),
                                contract_fingerprint(transition),
                                transition.schema_version,
                            ),
                        )
                        self._insert_audit_event(cursor, transition_event)
        except RetrainedCandidateConflictError:
            raise
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "23505":
                raise RetrainedCandidateConflictError(decision.decided_by) from exc
            raise
        return decision

    def get_retrained_model_package_by_model(
        self,
        organization_id: str,
        project_id: str,
        model_version_id: str,
    ) -> RetrainedModelPackageManifest | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest
                    FROM retrained_model_packages
                    WHERE project_id = %s AND model_version_id = %s
                    """,
                    (project_id, model_version_id),
                )
                rows = cursor.fetchall()
                return (
                    RetrainedModelPackageManifest.model_validate(rows[0]["manifest"])
                    if rows
                    else None
                )

    def get_retrained_model_package(
        self,
        organization_id: str,
        project_id: str,
        deployment_id: str,
    ) -> RetrainedModelPackageManifest | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest
                    FROM retrained_model_packages
                    WHERE project_id = %s AND deployment_id = %s
                    """,
                    (project_id, deployment_id),
                )
                rows = cursor.fetchall()
                return (
                    RetrainedModelPackageManifest.model_validate(rows[0]["manifest"])
                    if rows
                    else None
                )

    def list_retrained_model_packages(
        self,
        organization_id: str,
        project_id: str,
    ) -> list[RetrainedModelPackageManifest]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT manifest
                    FROM retrained_model_packages
                    WHERE project_id = %s
                    ORDER BY created_at DESC, deployment_id DESC
                    """,
                    (project_id,),
                )
                return [
                    RetrainedModelPackageManifest.model_validate(row["manifest"])
                    for row in cursor.fetchall()
                ]

    def publish_retrained_model_package(
        self,
        manifest: RetrainedModelPackageManifest,
        event: AuditEvent,
        idempotency_key: str,
    ) -> RetrainedModelPackageManifest:
        try:
            with self._connect() as connection:
                with connection.cursor() as cursor:
                    self._set_tenant(cursor, manifest.organization_id)
                    cursor.execute(
                        """
                        SELECT mv.state,
                               rcc.manifest AS candidate_manifest,
                               rcat.transition AS acceptance_transition,
                               mp.manifest AS incumbent_manifest
                        FROM model_versions AS mv
                        JOIN retrained_challenger_candidates AS rcc
                          ON rcc.model_version_id = mv.id
                         AND rcc.organization_id = mv.organization_id
                        JOIN retrained_candidate_acceptance_transitions AS rcat
                          ON rcat.model_version_id = mv.id
                         AND rcat.organization_id = mv.organization_id
                        JOIN model_packages AS mp
                          ON mp.deployment_id = %s
                         AND mp.organization_id = mv.organization_id
                        WHERE mv.organization_id = %s AND mv.project_id = %s
                          AND mv.id = %s AND rcc.candidate_id = %s
                        FOR UPDATE OF mv
                        """,
                        (
                            manifest.incumbent_package.deployment_id,
                            manifest.organization_id,
                            manifest.project_id,
                            manifest.model_version_id,
                            manifest.candidate_id,
                        ),
                    )
                    rows = cursor.fetchall()
                    if (
                        len(rows) != 1
                        or rows[0]["state"] != "accepted"
                        or RetrainedChallengerCandidate.model_validate(
                            rows[0]["candidate_manifest"]
                        )
                        != manifest.candidate
                        or RetrainedCandidateAcceptanceTransition.model_validate(
                            rows[0]["acceptance_transition"]
                        )
                        != manifest.acceptance_transition
                        or ModelPackageManifest.model_validate(
                            rows[0]["incumbent_manifest"]
                        )
                        != manifest.incumbent_package
                        or event.organization_id != manifest.organization_id
                    ):
                        raise RetrainedModelPackageConflictError(
                            manifest.model_version_id
                        )
                    cursor.execute(
                        """
                        INSERT INTO retrained_model_packages (
                            deployment_id, organization_id, project_id,
                            packaging_run_id, candidate_id, comparison_id,
                            challenger_id, proposal_id, model_version_id,
                            preparation_run_id, acceptance_transition_id,
                            incumbent_deployment_id, state, image_digest,
                            source_model_sha256, manifest, manifest_sha256,
                            idempotency_key, accepted_at, created_at, created_by,
                            schema_version
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s, %s
                        )
                        """,
                        (
                            manifest.deployment_id,
                            manifest.organization_id,
                            manifest.project_id,
                            manifest.packaging_run_id,
                            manifest.candidate_id,
                            manifest.comparison_id,
                            manifest.challenger_id,
                            manifest.proposal_id,
                            manifest.model_version_id,
                            manifest.preparation_run_id,
                            manifest.acceptance_transition.transition_id,
                            manifest.incumbent_package.deployment_id,
                            manifest.state,
                            manifest.image.image_digest,
                            manifest.source_model_sha256,
                            json.dumps(manifest.model_dump(mode="json"), sort_keys=True),
                            contract_fingerprint(manifest),
                            idempotency_key,
                            manifest.accepted_at,
                            manifest.created_at,
                            manifest.created_by,
                            manifest.schema_version,
                        ),
                    )
                    self._insert_audit_event(cursor, event)
        except RetrainedModelPackageConflictError:
            raise
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "23505":
                raise RetrainedModelPackageConflictError(idempotency_key) from exc
            raise
        return manifest

    def append_audit_event(self, event: AuditEvent) -> AuditEvent:
        try:
            with self._connect() as connection:
                with connection.cursor() as cursor:
                    self._set_tenant(cursor, event.organization_id)
                    self._insert_audit_event(cursor, event)
        except Exception as exc:
            if getattr(exc, "sqlstate", None) == "23505":
                raise BatchExecutionConflictError(event.id) from exc
            raise
        return event

    @staticmethod
    def _insert_batch_attempt_transition(
        cursor: Cursor,
        transition: BatchAttemptTransition,
    ) -> None:
        cursor.execute(
            """
            INSERT INTO batch_prediction_attempt_transitions (
                transition_id, organization_id, project_id, batch_job_id,
                attempt_id, attempt_number, sequence, state,
                orchestrator_run_id, failure_code, occurred_at,
                transition, transition_sha256, schema_version
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s::jsonb, %s, %s
            )
            """,
            (
                transition.transition_id,
                transition.organization_id,
                transition.project_id,
                transition.batch_job_id,
                transition.attempt_id,
                transition.attempt_number,
                transition.sequence,
                transition.state,
                transition.orchestrator_run_id,
                transition.failure_code,
                transition.occurred_at,
                json.dumps(transition.model_dump(mode="json"), sort_keys=True),
                contract_fingerprint(transition),
                transition.schema_version,
            ),
        )

    @staticmethod
    def _insert_batch_prediction_manifest(
        cursor: Cursor,
        manifest: BatchPredictionManifest,
    ) -> None:
        cursor.execute(
            """
            INSERT INTO batch_prediction_jobs (
                batch_job_id, organization_id, project_id,
                deployment_id, model_version_id, status,
                package_manifest_sha256, input_sha256, output_sha256,
                manifest, manifest_sha256, idempotency_key,
                submitted_at, started_at, completed_at,
                requested_by, executed_by, schema_version
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s::jsonb, %s, %s, %s, %s, %s, %s, %s, %s
            )
            """,
            (
                manifest.batch_job_id,
                manifest.organization_id,
                manifest.project_id,
                manifest.deployment_id,
                manifest.model_version_id,
                manifest.state,
                manifest.package_manifest_sha256,
                manifest.input_artifact.sha256,
                manifest.output_artifact.sha256,
                json.dumps(manifest.model_dump(mode="json"), sort_keys=True),
                contract_fingerprint(manifest),
                manifest.idempotency_key,
                manifest.submitted_at,
                manifest.started_at,
                manifest.completed_at,
                manifest.requested_by,
                manifest.executed_by,
                manifest.schema_version,
            ),
        )

    @staticmethod
    def _insert_audit_event(cursor: Cursor, event: AuditEvent) -> None:
        cursor.execute(
            """
            INSERT INTO audit_events (
                id, organization_id, actor_id, action, resource_type,
                resource_id, resource_evidence_sha256, outcome,
                occurred_at, correlation_id, reason_code,
                policy_version, previous_event_id, payload_sha256,
                schema_version
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s
            )
            """,
            (
                event.id,
                event.organization_id,
                event.actor_id,
                event.action,
                event.resource_type,
                event.resource_id,
                event.resource_evidence_sha256,
                event.outcome,
                event.occurred_at,
                event.correlation_id,
                event.reason_code,
                event.policy_version,
                event.previous_event_id,
                event.payload_sha256,
                event.schema_version,
            ),
        )

    def list_audit_events(self, organization_id: str) -> list[AuditEvent]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._set_tenant(cursor, organization_id)
                cursor.execute(
                    """
                    SELECT id, organization_id, actor_id, action, resource_type,
                           resource_id, resource_evidence_sha256, outcome, occurred_at,
                           correlation_id, reason_code, policy_version, previous_event_id,
                           payload_sha256, schema_version
                    FROM audit_events
                    ORDER BY occurred_at DESC
                    """
                )
                return [AuditEvent.model_validate(row) for row in cursor.fetchall()]
