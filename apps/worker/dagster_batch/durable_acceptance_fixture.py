"""Live PostgreSQL/S3/Dagster acceptance for the durable scoring path.

This fixture is intentionally separate from the network-isolated image fixture. It
publishes a governed, non-production model package, submits one batch through the
real Dagster GraphQL adapter, and verifies the durable Parquet result.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import hashlib
from importlib import metadata
from io import BytesIO
import json
import os
from pathlib import Path
import re
import time
import zipfile

import numpy as np
import pyarrow.parquet as pq
import psycopg

from nunmai_adapters.autogluon_candidate import AutoGluonTabularTrainer
from nunmai_adapters.bentoml_package import (
    PREPROCESSOR_SOURCE,
    SERVICE_SOURCE,
    PackageBuildResult,
    _predict_bundle,
)
from nunmai_adapters.inference_transformer import transform_rows
from nunmai_adapters.orchestration import DagsterGraphQLBatchOrchestrator
from nunmai_api.artifact_dependencies import get_artifact_store
from nunmai_api.baseline_service import LogisticBaselineService, SERVICE_ACTOR_ID
from nunmai_api.batch_execution_service import BatchExecutionCoordinator
from nunmai_api.batch_prediction_dependencies import get_batch_prediction_runtime
from nunmai_api.candidate_service import AutoGluonCandidateService
from nunmai_api.csv_pipeline import CsvSnapshotProfileService
from nunmai_api.model_package_service import BentoMLModelPackageService
from nunmai_api.models import AuditEvent, Project, ProjectStatus
from nunmai_api.postgres_repository import PostgresRepository
from nunmai_api.prediction_design_service import PredictionDesignPlanner
from nunmai_api.preparation_service import PreparedDatasetService
from nunmai_contracts.candidate import CandidateRecommendation
from nunmai_contracts.candidate_acceptance import (
    create_candidate_acceptance_transition,
)
from nunmai_contracts.batch_prediction import BATCH_OUTPUT_COLUMNS
from nunmai_contracts.governance import (
    ActorRole,
    ApprovalDecision,
    ApprovalDecisionKind,
    AuditAction,
    AuditOutcome,
    ModelVersionState,
    ResourceType,
    audit_payload_fingerprint,
    contract_fingerprint,
)
from nunmai_contracts.identifiers import idempotent_id
from nunmai_contracts.prediction_design import (
    FeatureAvailability,
    PredictionDesignRequest,
    build_prediction_design_review,
)


ACCEPTANCE_NAMESPACE = os.getenv("NUNMAI_ACCEPTANCE_NAMESPACE", "v3")
if re.fullmatch(r"[A-Za-z0-9._-]{2,40}", ACCEPTANCE_NAMESPACE) is None:
    raise RuntimeError("NUNMAI_ACCEPTANCE_NAMESPACE is invalid")
ORGANIZATION_ID = idempotent_id(
    "org", "durable-scoring-acceptance", ACCEPTANCE_NAMESPACE, "organization"
)
PROJECT_ID = idempotent_id(
    "prj", "durable-scoring-acceptance", ACCEPTANCE_NAMESPACE, "project"
)
REQUESTER_ID = idempotent_id(
    "usr", "durable-scoring-acceptance", ACCEPTANCE_NAMESPACE, "requester"
)
REVIEWER_ID = idempotent_id(
    "usr", "durable-scoring-acceptance", ACCEPTANCE_NAMESPACE, "reviewer"
)
CORRELATION_ID = f"corr-local-durable-scoring-acceptance-{ACCEPTANCE_NAMESPACE}"
SNAPSHOT_KEY = f"durable-scoring-snapshot-{ACCEPTANCE_NAMESPACE}"
DESIGN_KEY = f"durable-scoring-design-{ACCEPTANCE_NAMESPACE}"
PREPARATION_KEY = f"durable-scoring-preparation-{ACCEPTANCE_NAMESPACE}"
BASELINE_KEY = f"durable-scoring-baseline-{ACCEPTANCE_NAMESPACE}"
CANDIDATE_KEY = f"durable-scoring-candidate-{ACCEPTANCE_NAMESPACE}"
PACKAGE_KEY = f"durable-scoring-package-{ACCEPTANCE_NAMESPACE}"
BATCH_KEY = f"durable-scoring-batch-{ACCEPTANCE_NAMESPACE}"


def _audit_event(
    *,
    action: AuditAction,
    resource_type: ResourceType,
    resource_id: str,
    actor_id: str,
    occurred_at: datetime,
    evidence_sha256: str | None,
    policy_version: str | None,
    previous_event_id: str | None = None,
    event_id: str | None = None,
) -> AuditEvent:
    resolved_id = event_id or idempotent_id(
        "aud", resource_id, action.value, CORRELATION_ID
    )
    payload_sha256 = audit_payload_fingerprint(
        event_id=resolved_id,
        organization_id=ORGANIZATION_ID,
        actor_id=actor_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        resource_evidence_sha256=evidence_sha256,
        outcome=AuditOutcome.SUCCESS,
        occurred_at=occurred_at,
        correlation_id=CORRELATION_ID,
        policy_version=policy_version,
        previous_event_id=previous_event_id,
    )
    return AuditEvent(
        id=resolved_id,
        organization_id=ORGANIZATION_ID,
        actor_id=actor_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        resource_evidence_sha256=evidence_sha256,
        outcome=AuditOutcome.SUCCESS,
        occurred_at=occurred_at,
        correlation_id=CORRELATION_ID,
        reason_code=None,
        policy_version=policy_version,
        previous_event_id=previous_event_id,
        payload_sha256=payload_sha256,
    )


def _training_csv(row_count: int = 240) -> bytes:
    rows = [
        "customer_id,as_of_date,raw_signal,raw_interaction,raw_noise,churned"
    ]
    start = datetime(2025, 1, 1, tzinfo=UTC)
    for index in range(row_count):
        signal = np.sin(index * 0.31)
        interaction = np.cos(index * 0.17)
        noise = np.sin(index * 1.71) * 0.05
        target = signal * interaction + noise > 0
        as_of = (start + timedelta(days=index)).date().isoformat()
        rows.append(
            f"C{index:04d},{as_of},{signal:.12f},{interaction:.12f},"
            f"{noise:.12f},{str(bool(target)).lower()}"
        )
    return ("\n".join(rows) + "\n").encode("utf-8")


def _batch_csv(columns: list[str], row_count: int = 24) -> bytes:
    header = ["customer_ref", "event_time", *columns]
    rows = [",".join(header)]
    for index in range(row_count):
        values = {
            "raw_signal": float(np.sin((index + 500) * 0.31)),
            "raw_interaction": float(np.cos((index + 500) * 0.17)),
            "raw_noise": float(np.sin((index + 500) * 1.71) * 0.05),
        }
        ordered = [f"{values[column]:.12f}" for column in columns]
        rows.append(
            ",".join(
                [
                    f"acceptance-{index:04d}",
                    f"2026-08-25T12:{index:02d}:00Z",
                    *ordered,
                ]
            )
        )
    return ("\n".join(rows) + "\n").encode("utf-8")


def _zip(files: dict[str, bytes]) -> bytes:
    output = BytesIO()
    with zipfile.ZipFile(
        output, "w", compression=zipfile.ZIP_DEFLATED
    ) as archive:
        for name, content in sorted(files.items()):
            archive.writestr(name, content)
    return output.getvalue()


class LocalAcceptedPackager:
    """Build the immutable package archive without nesting Docker in Docker."""

    packager_name = "bentoml"

    def __init__(self, image_digest: str) -> None:
        if not image_digest.startswith("sha256:") or len(image_digest) != 71:
            raise ValueError("NUNMAI_ACCEPTANCE_IMAGE_DIGEST must be a sha256 digest")
        self.image_digest = image_digest

    def build_and_verify(self, **kwargs: object) -> PackageBuildResult:
        model_bundle = bytes(kwargs["model_bundle"])
        signature_json = bytes(kwargs["signature_json"])
        transformer_json = bytes(kwargs["transformer_json"])
        feature_names = list(kwargs["feature_names"])
        selected_model_name = str(kwargs["selected_model_name"])
        parity_raw_rows = list(kwargs["parity_raw_rows"])
        parity_features = np.asarray(kwargs["parity_features"], dtype=np.float64)
        dependency_lock = Path("/opt/nunmai/requirements.lock").read_bytes()
        package_bundle = _zip(
            {
                "candidate-model.zip": model_bundle,
                "signature.json": signature_json,
                "transformer.json": transformer_json,
                "service.py": SERVICE_SOURCE,
                "inference_transformer.py": PREPROCESSOR_SOURCE,
                "env/python/requirements.lock": dependency_lock,
            }
        )
        packaged_features = transform_rows(
            json.loads(transformer_json), parity_raw_rows, feature_names
        )
        source_probabilities = _predict_bundle(
            model_bundle,
            feature_names,
            selected_model_name,
            parity_features,
        )
        packaged_probabilities = _predict_bundle(
            model_bundle,
            feature_names,
            selected_model_name,
            packaged_features,
        )
        deployment_id = str(kwargs["deployment_id"])
        model_version_id = str(kwargs["model_version_id"])
        compact_deployment = deployment_id.removeprefix("dep_").replace("-", "")
        compact_model = model_version_id.removeprefix("mdl_").replace("-", "")
        return PackageBuildResult(
            packager_version=metadata.version("bentoml"),
            bento_tag=f"nunmai_{compact_deployment}:{compact_model}",
            service_source_sha256=hashlib.sha256(SERVICE_SOURCE).hexdigest(),
            preprocessor_source_sha256=hashlib.sha256(
                PREPROCESSOR_SOURCE
            ).hexdigest(),
            dependency_lock_sha256=hashlib.sha256(dependency_lock).hexdigest(),
            package_bundle=package_bundle,
            image_reference=f"nunmai-batch-worker:local@{self.image_digest}",
            image_digest=self.image_digest,
            source_probabilities=source_probabilities,
            packaged_probabilities=packaged_probabilities,
            packaged_features=packaged_features,
            packaged_model_sha256=hashlib.sha256(model_bundle).hexdigest(),
            packaged_signature_sha256=hashlib.sha256(signature_json).hexdigest(),
            packaged_transformer_sha256=hashlib.sha256(
                transformer_json
            ).hexdigest(),
        )


def _ensure_organization(database_url: str) -> None:
    with psycopg.connect(database_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO organizations (id, name)
                VALUES (%s, %s)
                ON CONFLICT (id) DO NOTHING
                """,
                (ORGANIZATION_ID, "Local durable scoring acceptance"),
            )


def _create_lifecycle(repository: PostgresRepository, store, image_digest: str):
    now = datetime.now(UTC)
    project = Project(
        id=PROJECT_ID,
        organization_id=ORGANIZATION_ID,
        name="Local durable scoring acceptance",
        description="Non-production lifecycle evidence for the local scoring stack.",
        prediction_goal="Verify governed durable batch scoring end to end.",
        status=ProjectStatus.DRAFT,
        created_at=now,
        created_by=REQUESTER_ID,
    )
    retained_project = repository.get_project(ORGANIZATION_ID, PROJECT_ID)
    if retained_project is None:
        repository.create_project(
            project,
            _audit_event(
                action=AuditAction.PROJECT_CREATED,
                resource_type=ResourceType.PROJECT,
                resource_id=project.id,
                actor_id=REQUESTER_ID,
                occurred_at=now,
                evidence_sha256=None,
                policy_version=None,
            ),
        )
    elif (
        retained_project.name != project.name
        or retained_project.created_by != project.created_by
    ):
        raise RuntimeError("acceptance project identity does not match the fixture")

    dataset_version_id = idempotent_id(
        "dsv",
        ORGANIZATION_ID,
        PROJECT_ID,
        "csv-snapshot-profile-v1",
        SNAPSHOT_KEY,
    )
    profile = repository.get_snapshot_profile(
        ORGANIZATION_ID, PROJECT_ID, dataset_version_id
    )
    if profile is None:
        profile = CsvSnapshotProfileService(store).execute(
            organization_id=ORGANIZATION_ID,
            project_id=PROJECT_ID,
            actor_id=REQUESTER_ID,
            correlation_id=CORRELATION_ID,
            idempotency_key=SNAPSHOT_KEY,
            display_name="durable-scoring-acceptance.csv",
            content=_training_csv(),
        )
        repository.publish_snapshot_profile(
            profile,
            _audit_event(
                action=AuditAction.SNAPSHOT_PUBLISHED,
                resource_type=ResourceType.DATASET_VERSION,
                resource_id=profile.snapshot.dataset_version_id,
                actor_id=profile.profile.created_by,
                occurred_at=profile.profile.created_at,
                evidence_sha256=contract_fingerprint(profile),
                policy_version="csv-snapshot-profile-v1",
            ),
            SNAPSHOT_KEY,
        )

    design_request = PredictionDesignRequest(
        dataset_version_id=profile.snapshot.dataset_version_id,
        target="churned",
        positive_class=True,
        entity_keys=["customer_id"],
        as_of_column="as_of_date",
        column_availability=[
            {
                "column_name": column,
                "availability": FeatureAvailability.AT_PREDICTION,
            }
            for column in ["raw_signal", "raw_interaction", "raw_noise"]
        ],
        primary_metric="roc_auc",
        business_cost={"false_negative": 5.0, "false_positive": 1.0},
    )
    planner = PredictionDesignPlanner()
    proposal = planner.propose(
        evidence=profile,
        request=design_request,
        requested_by=REQUESTER_ID,
        correlation_id=CORRELATION_ID,
        idempotency_key=DESIGN_KEY,
    )
    proposal_sha256 = contract_fingerprint(proposal)
    repository.publish_prediction_design(
        proposal,
        [
            _audit_event(
                action=AuditAction.PLAN_VALIDATED,
                resource_type=ResourceType.PIPELINE_PLAN,
                resource_id=proposal.plan.plan_id,
                actor_id=REQUESTER_ID,
                occurred_at=proposal.approval_request.requested_at,
                evidence_sha256=proposal_sha256,
                policy_version=planner.version,
            ),
            _audit_event(
                action=AuditAction.APPROVAL_REQUESTED,
                resource_type=ResourceType.APPROVAL,
                resource_id=proposal.approval_request.approval_id,
                actor_id=REQUESTER_ID,
                occurred_at=proposal.approval_request.requested_at,
                evidence_sha256=proposal.approval_request_sha256,
                policy_version=proposal.approval_request.policy.policy_version,
                event_id=idempotent_id(
                    "aud", proposal.approval_request.approval_id, "requested"
                ),
            ),
        ],
        DESIGN_KEY,
    )

    design_decided_at = proposal.approval_request.requested_at + timedelta(seconds=1)
    design_decision = ApprovalDecision(
        decision_id=idempotent_id(
            "apd", proposal.approval_request.approval_id, REVIEWER_ID
        ),
        approval_id=proposal.approval_request.approval_id,
        organization_id=ORGANIZATION_ID,
        project_id=PROJECT_ID,
        decision=ApprovalDecisionKind.APPROVE,
        decided_by=REVIEWER_ID,
        actor_roles=[ActorRole.ML_REVIEWER],
        decided_at=design_decided_at,
        rationale="The synthetic point-in-time design is suitable for local acceptance.",
        request_fingerprint=proposal.approval_request_sha256,
        correlation_id=CORRELATION_ID,
    )
    repository.append_approval_decision(
        design_decision,
        _audit_event(
            action=AuditAction.APPROVAL_DECIDED,
            resource_type=ResourceType.APPROVAL,
            resource_id=design_decision.approval_id,
            actor_id=REVIEWER_ID,
            occurred_at=design_decided_at,
            evidence_sha256=contract_fingerprint(design_decision),
            policy_version=proposal.approval_request.policy.policy_version,
            previous_event_id=idempotent_id(
                "aud", proposal.approval_request.approval_id, "requested"
            ),
        ),
    )
    review = build_prediction_design_review(
        proposal, [design_decision], design_decided_at
    )

    preparation_service = PreparedDatasetService(store)
    prepared = preparation_service.execute(
        review=review,
        evidence=profile,
        authorized_at=design_decided_at,
        idempotency_key=PREPARATION_KEY,
    )
    repository.publish_prepared_dataset(
        prepared,
        _audit_event(
            action=AuditAction.PREPARATION_COMPLETED,
            resource_type=ResourceType.RUN,
            resource_id=prepared.preparation_run_id,
            actor_id=prepared.created_by,
            occurred_at=prepared.created_at,
            evidence_sha256=contract_fingerprint(prepared),
            policy_version=preparation_service.version,
        ),
        PREPARATION_KEY,
    )

    baseline_service = LogisticBaselineService(store)
    baseline = baseline_service.execute(
        review=review,
        prepared=prepared,
        authorized_at=design_decided_at,
    )
    repository.publish_baseline_experiment(
        baseline,
        _audit_event(
            action=AuditAction.MODEL_REGISTERED,
            resource_type=ResourceType.MODEL_VERSION,
            resource_id=baseline.model_version_id,
            actor_id=baseline.created_by,
            occurred_at=baseline.created_at,
            evidence_sha256=contract_fingerprint(baseline),
            policy_version=baseline_service.version,
        ),
        BASELINE_KEY,
    )

    candidate_service = AutoGluonCandidateService(
        store,
        AutoGluonTabularTrainer(),
        code_image_digest=image_digest,
        max_time_limit_seconds=120,
        allowed_model_types=["GBM"],
    )
    candidate = candidate_service.execute(
        review=review,
        prepared=prepared,
        baseline=baseline,
        authorized_at=design_decided_at,
        correlation_id=CORRELATION_ID,
    )
    if candidate.recommendation != CandidateRecommendation.NOMINATE:
        raise RuntimeError(
            "acceptance candidate was not nominated: "
            + ",".join(candidate.recommendation_reasons)
        )
    candidate_sha256 = contract_fingerprint(candidate)
    repository.publish_candidate_experiment(
        candidate,
        [
            _audit_event(
                action=AuditAction.MODEL_REGISTERED,
                resource_type=ResourceType.MODEL_VERSION,
                resource_id=candidate.model_version_id,
                actor_id=candidate.created_by,
                occurred_at=candidate.created_at,
                evidence_sha256=candidate_sha256,
                policy_version=candidate_service.version,
            ),
            _audit_event(
                action=AuditAction.MODEL_NOMINATED,
                resource_type=ResourceType.MODEL_VERSION,
                resource_id=candidate.model_version_id,
                actor_id=candidate.created_by,
                occurred_at=candidate.created_at,
                evidence_sha256=candidate_sha256,
                policy_version=candidate_service.version,
            ),
            _audit_event(
                action=AuditAction.APPROVAL_REQUESTED,
                resource_type=ResourceType.APPROVAL,
                resource_id=candidate.approval_request.approval_id,
                actor_id=candidate.created_by,
                occurred_at=candidate.approval_request.requested_at,
                evidence_sha256=candidate.approval_request_sha256,
                policy_version=candidate.approval_request.policy.policy_version,
                event_id=idempotent_id(
                    "aud", candidate.approval_request.approval_id, "requested"
                ),
            ),
        ],
        CANDIDATE_KEY,
    )

    accepted_at = candidate.approval_request.requested_at + timedelta(seconds=1)
    acceptance_decision = ApprovalDecision(
        decision_id=idempotent_id(
            "apd", candidate.approval_request.approval_id, REVIEWER_ID
        ),
        approval_id=candidate.approval_request.approval_id,
        organization_id=ORGANIZATION_ID,
        project_id=PROJECT_ID,
        decision=ApprovalDecisionKind.APPROVE,
        decided_by=REVIEWER_ID,
        actor_roles=[ActorRole.ML_REVIEWER],
        decided_at=accepted_at,
        rationale="The bounded local candidate passed the acceptance evidence gates.",
        request_fingerprint=candidate.approval_request_sha256,
        correlation_id=CORRELATION_ID,
    )
    transition = create_candidate_acceptance_transition(
        transition_id=idempotent_id(
            "mst", candidate.model_version_id, candidate.approval_request.approval_id
        ),
        candidate=candidate,
        decisions=[acceptance_decision],
        triggering_decision=acceptance_decision,
    )
    decision_event = _audit_event(
        action=AuditAction.APPROVAL_DECIDED,
        resource_type=ResourceType.APPROVAL,
        resource_id=acceptance_decision.approval_id,
        actor_id=REVIEWER_ID,
        occurred_at=accepted_at,
        evidence_sha256=contract_fingerprint(acceptance_decision),
        policy_version=candidate.approval_request.policy.policy_version,
        previous_event_id=idempotent_id(
            "aud", candidate.approval_request.approval_id, "requested"
        ),
    )
    repository.append_candidate_acceptance_decision(
        acceptance_decision,
        decision_event,
        transition,
        _audit_event(
            action=AuditAction.MODEL_ACCEPTED,
            resource_type=ResourceType.MODEL_VERSION,
            resource_id=candidate.model_version_id,
            actor_id=REVIEWER_ID,
            occurred_at=transition.transitioned_at,
            evidence_sha256=contract_fingerprint(transition),
            policy_version=candidate.approval_request.policy.policy_version,
            previous_event_id=decision_event.id,
            event_id=idempotent_id(
                "aud", transition.transition_id, "transitioned"
            ),
        ),
    )

    package_service = BentoMLModelPackageService(
        store,
        LocalAcceptedPackager(image_digest),
        packager_image_digest=image_digest,
    )
    package = package_service.execute(
        candidate=candidate,
        acceptance_transition=transition,
        prepared=prepared,
        current_model_state=ModelVersionState.ACCEPTED,
    )
    repository.publish_model_package(
        package,
        _audit_event(
            action=AuditAction.DEPLOYMENT_PACKAGED,
            resource_type=ResourceType.DEPLOYMENT,
            resource_id=package.deployment_id,
            actor_id=package.created_by,
            occurred_at=package.created_at,
            evidence_sha256=contract_fingerprint(package),
            policy_version=package_service.version,
            previous_event_id=idempotent_id(
                "aud", transition.transition_id, "transitioned"
            ),
            event_id=idempotent_id("aud", package.deployment_id, "packaged"),
        ),
        PACKAGE_KEY,
    )
    return package


def _await_terminal(
    coordinator: BatchExecutionCoordinator,
    job,
    *,
    timeout_seconds: float = 180,
):
    deadline = time.monotonic() + timeout_seconds
    while job.completed_at is None and time.monotonic() < deadline:
        time.sleep(1)
        job = coordinator.reconcile(
            organization_id=ORGANIZATION_ID,
            project_id=PROJECT_ID,
            batch_job_id=job.submission.batch_job_id,
        )
    if job.completed_at is None:
        raise RuntimeError("durable batch acceptance timed out")
    return job


def main() -> None:
    database_url = os.environ["NUNMAI_DATABASE_URL"]
    image_digest = os.environ["NUNMAI_ACCEPTANCE_IMAGE_DIGEST"]
    _ensure_organization(database_url)
    repository = PostgresRepository(database_url)
    store = get_artifact_store()
    packages = repository.list_model_packages(ORGANIZATION_ID, PROJECT_ID)
    package = packages[0] if packages else None
    if package is None:
        package = _create_lifecycle(repository, store, image_digest)

    orchestrator = DagsterGraphQLBatchOrchestrator(
        os.getenv("NUNMAI_DAGSTER_GRAPHQL_URL", "http://orchestrator-web:3000")
    )
    coordinator = BatchExecutionCoordinator(
        repository,
        store,
        get_batch_prediction_runtime(),
        orchestrator,
    )
    job = coordinator.submit(
        package=package,
        raw_csv=_batch_csv(package.serving_input_columns),
        entity_key_column="customer_ref",
        event_time_column="event_time",
        requested_by=REQUESTER_ID,
        correlation_id=CORRELATION_ID,
        idempotency_key=BATCH_KEY,
    )
    job = _await_terminal(coordinator, job)
    if job.state.value == "failed" and job.retry_permitted:
        job = coordinator.retry(
            organization_id=ORGANIZATION_ID,
            project_id=PROJECT_ID,
            batch_job_id=job.submission.batch_job_id,
            requested_by=REQUESTER_ID,
            correlation_id=CORRELATION_ID,
            rationale="The local Dagster runtime configuration was corrected.",
        )
        job = _await_terminal(coordinator, job)
    if job.state.value != "succeeded" or job.result is None:
        failure = job.attempts[-1].failure_code or job.state.value
        raise RuntimeError(f"durable batch acceptance failed: {failure}")

    output_bytes = store.read_bytes(job.result.output_artifact.uri)
    output = pq.read_table(BytesIO(output_bytes))
    if output.num_rows != 24 or output.column_names != BATCH_OUTPUT_COLUMNS:
        raise RuntimeError("durable Parquet output contract changed")
    probabilities = np.asarray(
        output.column("positive_probability").to_pylist(), dtype=np.float64
    )
    if not np.all(np.isfinite(probabilities)) or np.any(probabilities < 0) or np.any(
        probabilities > 1
    ):
        raise RuntimeError("durable Parquet probabilities are invalid")

    evidence = {
        "schema_version": "1.0.0",
        "passed": True,
        "state": job.state.value,
        "dagster_run_id": job.attempts[-1].orchestrator_run_id,
        "transition_states": [
            item.state.value for item in job.attempts[-1].transitions
        ],
        "batch_job_id": job.submission.batch_job_id,
        "deployment_id": package.deployment_id,
        "model_version_id": package.model_version_id,
        "row_count": output.num_rows,
        "output_sha256": hashlib.sha256(output_bytes).hexdigest(),
        "package_sha256": package.package_artifact.sha256,
        "image_digest": package.image.image_digest,
        "production_traffic_authorized": package.production_traffic_authorized,
    }
    print(json.dumps(evidence, sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
