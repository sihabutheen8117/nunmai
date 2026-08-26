"""FastAPI entry point for the Nunmai Phase 0 control plane."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Query, Response, status

from nunmai_adapters.artifacts import ArtifactConflictError, ArtifactStore
from nunmai_adapters.autogluon_candidate import CandidateTrainer
from nunmai_adapters.bentoml_package import ModelPackager
from nunmai_adapters.batch_prediction import BatchPredictionRuntime
from nunmai_adapters.orchestration import BatchOrchestrator
from nunmai_adapters.monitoring import MonitoringEngine
from nunmai_adapters.tracking import ExperimentTracker, ExperimentTrackingError
from nunmai_adapters.source import AdapterError, AdapterErrorCode
from nunmai_api.artifact_dependencies import get_artifact_store
from nunmai_api.artifact_retention_service import ArtifactRetentionService
from nunmai_api.baseline_service import BaselineTrainingError, LogisticBaselineService
from nunmai_api.batch_prediction_dependencies import get_batch_prediction_runtime
from nunmai_api.batch_prediction_service import (
    BatchPredictionError,
    BatchPredictionService,
    read_batch_prediction_output,
)
from nunmai_api.batch_execution_service import (
    BatchExecutionCoordinator,
    BatchExecutionPolicyError,
)
from nunmai_api.candidate_dependencies import get_candidate_trainer
from nunmai_api.candidate_service import (
    AutoGluonCandidateService,
    CandidateTrainingError,
)
from nunmai_api.model_package_service import (
    BentoMLModelPackageService,
    ModelPackagingError,
)
from nunmai_api.monitoring_dependencies import get_monitoring_engine
from nunmai_api.monitoring_service import (
    DelayedLabelService,
    MonitoringError,
    MonitoringReportService,
)
from nunmai_api.monitoring_alert_service import (
    MonitoringAlertError,
    MonitoringAlertService,
)
from nunmai_api.retraining_execution_service import (
    RetrainingExecutionError,
    RetrainingExecutionService,
)
from nunmai_api.retraining_acceptance_service import (
    RetrainingAcceptanceError,
    RetrainingAcceptanceService,
)
from nunmai_api.retrained_model_package_service import (
    RetrainedBentoMLModelPackageService,
)
from nunmai_api.orchestration_dependencies import get_batch_orchestrator
from nunmai_api.packaging_dependencies import get_model_packager
from nunmai_api.context import RequestContext, get_request_context
from nunmai_api.csv_pipeline import CsvPipelineError, CsvSnapshotProfileService
from nunmai_api.models import AuditEvent, HealthResponse, Project, ProjectCreate, ProjectStatus
from nunmai_api.prediction_design_service import (
    PredictionDesignError,
    PredictionDesignPlanner,
)
from nunmai_api.preparation_service import PreparationError, PreparedDatasetService
from nunmai_api.repository import (
    ApprovalDecisionConflictError,
    BatchExecutionConflictError,
    BatchPredictionConflictError,
    BaselineExperimentConflictError,
    CandidateAcceptanceConflictError,
    CandidateExperimentConflictError,
    DuplicateProjectNameError,
    OrganizationNotFoundError,
    PredictionDesignConflictError,
    PreparedDatasetConflictError,
    ModelPackageConflictError,
    DelayedLabelConflictError,
    MonitoringReportConflictError,
    MonitoringAlertConflictError,
    RetrainingComparisonConflictError,
    RetrainedCandidateConflictError,
    RetrainedModelPackageConflictError,
    Repository,
    SnapshotConflictError,
    get_repository,
)
from nunmai_api.tracking_dependencies import get_experiment_tracker
from nunmai_contracts.baseline import BaselineExperimentManifest
from nunmai_contracts.batch_prediction import BatchPredictionManifest
from nunmai_contracts.batch_execution import (
    BatchCancellationRequest,
    BatchPredictionJob,
    BatchRetryRequest,
)
from nunmai_contracts.candidate import (
    CandidateExperimentManifest,
    CandidateRecommendation,
)
from nunmai_contracts.candidate_acceptance import (
    CandidateAcceptanceDecisionRequest,
    CandidateAcceptanceReview,
    CandidateAcceptanceTransition,
    build_candidate_acceptance_review,
    create_candidate_acceptance_transition,
)
from nunmai_contracts.governance import (
    ApprovalDecision,
    ApprovalStatus,
    AuditAction,
    AuditOutcome,
    ModelVersionState,
    ResourceType,
    audit_payload_fingerprint,
    evaluate_approval,
)
from nunmai_contracts.identifiers import new_id
from nunmai_contracts.identifiers import idempotent_id
from nunmai_contracts.model_package import ModelPackageManifest
from nunmai_contracts.monitoring import (
    DelayedLabelBatchManifest,
    MonitoringReportManifest,
)
from nunmai_contracts.monitoring_alert import MonitoringAlertEvaluationManifest
from nunmai_contracts.profile import SnapshotProfileResult
from nunmai_contracts.prepared_dataset import PreparedDatasetManifest
from nunmai_contracts.prediction_design import (
    PredictionDesignDecisionRequest,
    PredictionDesignProposal,
    PredictionDesignRequest,
    PredictionDesignReview,
    build_prediction_design_review,
)
from nunmai_contracts.retraining_review import (
    RetrainingProposalDecisionRequest,
    RetrainingProposalReview,
    build_retraining_proposal_review,
)
from nunmai_contracts.retraining_execution import (
    RetrainingCandidateComparisonManifest,
    RetrainingExecutionRequest,
)
from nunmai_contracts.retraining_acceptance import (
    RetrainedCandidateAcceptanceReview,
    RetrainedCandidateAcceptanceTransition,
    RetrainedChallengerCandidate,
    RetrainedChallengerNominationRequest,
    build_retrained_candidate_acceptance_review,
    create_retrained_candidate_acceptance_transition,
)
from nunmai_contracts.retrained_model_package import RetrainedModelPackageManifest
from nunmai_contracts.source_snapshot import contract_fingerprint

app = FastAPI(
    title="Nunmai Control Plane",
    version="0.1.0",
    description="Governed predictive intelligence platform control-plane API.",
)


@app.get("/health/live", response_model=HealthResponse, tags=["health"])
def liveness() -> HealthResponse:
    return HealthResponse(status="ok")


@app.get("/health/ready", response_model=HealthResponse, tags=["health"])
def readiness() -> HealthResponse:
    return HealthResponse(status="ready")


@app.post(
    "/v1/projects",
    response_model=Project,
    status_code=status.HTTP_201_CREATED,
    tags=["projects"],
)
def create_project(
    payload: ProjectCreate,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> Project:
    now = datetime.now(UTC)
    project = Project(
        id=new_id("prj"),
        organization_id=context.organization_id,
        name=payload.name,
        description=payload.description,
        prediction_goal=payload.prediction_goal,
        status=ProjectStatus.DRAFT,
        created_at=now,
        created_by=context.actor_id,
    )
    event_id = new_id("aud")
    event = AuditEvent(
        id=event_id,
        organization_id=context.organization_id,
        actor_id=context.actor_id,
        action=AuditAction.PROJECT_CREATED,
        resource_type=ResourceType.PROJECT,
        resource_id=project.id,
        resource_evidence_sha256=None,
        outcome=AuditOutcome.SUCCESS,
        occurred_at=now,
        correlation_id=context.correlation_id,
        reason_code=None,
        policy_version=None,
        previous_event_id=None,
        payload_sha256=audit_payload_fingerprint(
            event_id=event_id,
            organization_id=context.organization_id,
            actor_id=context.actor_id,
            action=AuditAction.PROJECT_CREATED,
            resource_type=ResourceType.PROJECT,
            resource_id=project.id,
            resource_evidence_sha256=None,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=now,
            correlation_id=context.correlation_id,
        ),
    )
    try:
        return repository.create_project(project, event)
    except DuplicateProjectNameError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A project with this name already exists in the organization.",
        ) from exc
    except OrganizationNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="The organization does not exist.",
        ) from exc


@app.get("/v1/projects", response_model=list[Project], tags=["projects"])
def list_projects(
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> list[Project]:
    return repository.list_projects(context.organization_id)


@app.post(
    "/v1/projects/{project_id}/csv-snapshots",
    response_model=SnapshotProfileResult,
    status_code=status.HTTP_201_CREATED,
    tags=["datasets"],
)
def create_csv_snapshot_profile(
    project_id: str,
    csv_content: Annotated[bytes, Body(media_type="text/csv", min_length=1)],
    display_name: Annotated[
        str,
        Header(alias="X-Nunmai-File-Name", min_length=1, max_length=120),
    ],
    idempotency_key: Annotated[
        str,
        Header(
            alias="Idempotency-Key",
            min_length=16,
            max_length=200,
            pattern=r"^[A-Za-z0-9._:-]+$",
        ),
    ],
    content_type: Annotated[
        str,
        Header(alias="Content-Type", pattern=r"^text/csv(?:\s*;.*)?$"),
    ],
    delimiter: Annotated[str, Query(min_length=1, max_length=1)] = ",",
    quote_character: Annotated[str, Query(min_length=1, max_length=1)] = '"',
    has_header: bool = True,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
    artifact_store: ArtifactStore = Depends(get_artifact_store),
) -> SnapshotProfileResult:
    del content_type
    if repository.get_project(context.organization_id, project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")
    try:
        result = CsvSnapshotProfileService(artifact_store).execute(
            organization_id=context.organization_id,
            project_id=project_id,
            actor_id=context.actor_id,
            correlation_id=context.correlation_id,
            idempotency_key=idempotency_key,
            display_name=display_name,
            content=csv_content,
            delimiter=delimiter,
            quote_character=quote_character,
            has_header=has_header,
        )
    except ArtifactConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The idempotency key was already used for different CSV content.",
        ) from exc
    except CsvPipelineError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except AdapterError as exc:
        error_status = (
            status.HTTP_500_INTERNAL_SERVER_ERROR
            if exc.code == AdapterErrorCode.INTERNAL
            else status.HTTP_422_UNPROCESSABLE_CONTENT
        )
        raise HTTPException(status_code=error_status, detail=exc.safe_message) from exc

    evidence = contract_fingerprint(result.snapshot)
    occurred_at = result.profile.created_at
    event_id = idempotent_id(
        "aud",
        context.organization_id,
        project_id,
        idempotency_key,
        AuditAction.SNAPSHOT_PUBLISHED,
    )
    event = AuditEvent(
        id=event_id,
        organization_id=context.organization_id,
        actor_id=context.actor_id,
        action=AuditAction.SNAPSHOT_PUBLISHED,
        resource_type=ResourceType.DATASET_VERSION,
        resource_id=result.snapshot.dataset_version_id,
        resource_evidence_sha256=evidence,
        outcome=AuditOutcome.SUCCESS,
        occurred_at=occurred_at,
        correlation_id=context.correlation_id,
        reason_code=None,
        policy_version=None,
        previous_event_id=None,
        payload_sha256=audit_payload_fingerprint(
            event_id=event_id,
            organization_id=context.organization_id,
            actor_id=context.actor_id,
            action=AuditAction.SNAPSHOT_PUBLISHED,
            resource_type=ResourceType.DATASET_VERSION,
            resource_id=result.snapshot.dataset_version_id,
            resource_evidence_sha256=evidence,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=occurred_at,
            correlation_id=context.correlation_id,
        ),
    )
    try:
        return repository.publish_snapshot_profile(result, event, idempotency_key)
    except SnapshotConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The immutable dataset version already has different evidence.",
        ) from exc


@app.get(
    "/v1/projects/{project_id}/snapshot-profiles",
    response_model=list[SnapshotProfileResult],
    tags=["datasets"],
)
def list_snapshot_profiles(
    project_id: str,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> list[SnapshotProfileResult]:
    if repository.get_project(context.organization_id, project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")
    return repository.list_snapshot_profiles(context.organization_id, project_id)


@app.post(
    "/v1/projects/{project_id}/prediction-designs",
    response_model=PredictionDesignProposal,
    status_code=status.HTTP_201_CREATED,
    tags=["prediction-designs"],
)
def create_prediction_design(
    project_id: str,
    payload: PredictionDesignRequest,
    idempotency_key: Annotated[
        str,
        Header(
            alias="Idempotency-Key",
            min_length=16,
            max_length=180,
            pattern=r"^[A-Za-z0-9._:-]+$",
        ),
    ],
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> PredictionDesignProposal:
    if repository.get_project(context.organization_id, project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")
    evidence = repository.get_snapshot_profile(
        context.organization_id,
        project_id,
        payload.dataset_version_id,
    )
    if evidence is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Snapshot profile not found.",
        )
    planner = PredictionDesignPlanner()
    try:
        proposal = planner.propose(
            evidence=evidence,
            request=payload,
            requested_by=context.actor_id,
            correlation_id=context.correlation_id,
            idempotency_key=idempotency_key,
        )
    except PredictionDesignError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "prediction_design_blocked", "blockers": exc.blockers},
        ) from exc

    occurred_at = proposal.approval_request.requested_at
    plan_event_id = idempotent_id("aud", proposal.plan.plan_id, "validated")
    plan_event = AuditEvent(
        id=plan_event_id,
        organization_id=context.organization_id,
        actor_id=context.actor_id,
        action=AuditAction.PLAN_VALIDATED,
        resource_type=ResourceType.PIPELINE_PLAN,
        resource_id=proposal.plan.plan_id,
        resource_evidence_sha256=proposal.plan_sha256,
        outcome=AuditOutcome.SUCCESS,
        occurred_at=occurred_at,
        correlation_id=context.correlation_id,
        reason_code=None,
        policy_version=planner.version,
        previous_event_id=None,
        payload_sha256=audit_payload_fingerprint(
            event_id=plan_event_id,
            organization_id=context.organization_id,
            actor_id=context.actor_id,
            action=AuditAction.PLAN_VALIDATED,
            resource_type=ResourceType.PIPELINE_PLAN,
            resource_id=proposal.plan.plan_id,
            resource_evidence_sha256=proposal.plan_sha256,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=occurred_at,
            correlation_id=context.correlation_id,
            policy_version=planner.version,
        ),
    )
    approval_event_id = idempotent_id(
        "aud",
        proposal.approval_request.approval_id,
        "requested",
    )
    approval_event = AuditEvent(
        id=approval_event_id,
        organization_id=context.organization_id,
        actor_id=context.actor_id,
        action=AuditAction.APPROVAL_REQUESTED,
        resource_type=ResourceType.APPROVAL,
        resource_id=proposal.approval_request.approval_id,
        resource_evidence_sha256=proposal.approval_request_sha256,
        outcome=AuditOutcome.SUCCESS,
        occurred_at=occurred_at,
        correlation_id=context.correlation_id,
        reason_code=None,
        policy_version=proposal.approval_request.policy.policy_version,
        previous_event_id=plan_event_id,
        payload_sha256=audit_payload_fingerprint(
            event_id=approval_event_id,
            organization_id=context.organization_id,
            actor_id=context.actor_id,
            action=AuditAction.APPROVAL_REQUESTED,
            resource_type=ResourceType.APPROVAL,
            resource_id=proposal.approval_request.approval_id,
            resource_evidence_sha256=proposal.approval_request_sha256,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=occurred_at,
            correlation_id=context.correlation_id,
            policy_version=proposal.approval_request.policy.policy_version,
            previous_event_id=plan_event_id,
        ),
    )
    try:
        return repository.publish_prediction_design(
            proposal,
            [plan_event, approval_event],
            idempotency_key,
        )
    except PredictionDesignConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The prediction-design idempotency key already has different evidence.",
        ) from exc


@app.get(
    "/v1/projects/{project_id}/prediction-designs",
    response_model=list[PredictionDesignProposal],
    tags=["prediction-designs"],
)
def list_prediction_designs(
    project_id: str,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> list[PredictionDesignProposal]:
    if repository.get_project(context.organization_id, project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")
    return repository.list_prediction_designs(context.organization_id, project_id)


def _prediction_design_or_404(
    repository: Repository,
    organization_id: str,
    project_id: str,
    plan_id: str,
) -> PredictionDesignProposal:
    proposal = repository.get_prediction_design(
        organization_id,
        project_id,
        plan_id,
    )
    if proposal is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Prediction design not found.",
        )
    return proposal


def _review_at(
    repository: Repository,
    proposal: PredictionDesignProposal,
    evaluated_at: datetime,
) -> PredictionDesignReview:
    decisions = repository.list_approval_decisions(
        proposal.organization_id,
        proposal.approval_request.approval_id,
    )
    return build_prediction_design_review(proposal, decisions, evaluated_at)


def _matches_decision_request(
    decision: ApprovalDecision,
    payload: PredictionDesignDecisionRequest,
) -> bool:
    return (
        decision.decision == payload.decision
        and decision.actor_roles == payload.actor_roles
        and decision.rationale == payload.rationale
    )


@app.get(
    "/v1/projects/{project_id}/prediction-designs/{plan_id}",
    response_model=PredictionDesignReview,
    tags=["prediction-designs"],
)
def get_prediction_design_review(
    project_id: str,
    plan_id: str,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> PredictionDesignReview:
    proposal = _prediction_design_or_404(
        repository,
        context.organization_id,
        project_id,
        plan_id,
    )
    return _review_at(repository, proposal, datetime.now(UTC))


@app.post(
    "/v1/projects/{project_id}/prediction-designs/{plan_id}/decisions",
    response_model=PredictionDesignReview,
    status_code=status.HTTP_201_CREATED,
    tags=["prediction-designs"],
)
def decide_prediction_design(
    project_id: str,
    plan_id: str,
    payload: PredictionDesignDecisionRequest,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> PredictionDesignReview:
    proposal = _prediction_design_or_404(
        repository,
        context.organization_id,
        project_id,
        plan_id,
    )
    approval = proposal.approval_request
    if not context.actor_id.startswith("usr_"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an authenticated human reviewer can decide this approval.",
        )

    existing = repository.get_approval_decision_by_actor(
        context.organization_id,
        approval.approval_id,
        context.actor_id,
    )
    if existing is not None:
        if not _matches_decision_request(existing, payload):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This reviewer already submitted a different immutable decision.",
            )
        return _review_at(repository, proposal, datetime.now(UTC))

    decided_at = datetime.now(UTC)
    decision = ApprovalDecision(
        decision_id=idempotent_id("apd", approval.approval_id, context.actor_id),
        approval_id=approval.approval_id,
        organization_id=context.organization_id,
        project_id=project_id,
        decision=payload.decision,
        decided_by=context.actor_id,
        actor_roles=payload.actor_roles,
        decided_at=decided_at,
        rationale=payload.rationale,
        request_fingerprint=proposal.approval_request_sha256,
        correlation_id=context.correlation_id,
    )
    decisions = repository.list_approval_decisions(
        context.organization_id,
        approval.approval_id,
    )
    try:
        review = build_prediction_design_review(
            proposal,
            [*decisions, decision],
            decided_at,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc

    decision_evidence = contract_fingerprint(decision)
    event_id = idempotent_id("aud", decision.decision_id, "recorded")
    requested_event_id = idempotent_id("aud", approval.approval_id, "requested")
    event = AuditEvent(
        id=event_id,
        organization_id=context.organization_id,
        actor_id=context.actor_id,
        action=AuditAction.APPROVAL_DECIDED,
        resource_type=ResourceType.APPROVAL,
        resource_id=approval.approval_id,
        resource_evidence_sha256=decision_evidence,
        outcome=AuditOutcome.SUCCESS,
        occurred_at=decided_at,
        correlation_id=context.correlation_id,
        reason_code=None,
        policy_version=approval.policy.policy_version,
        previous_event_id=requested_event_id,
        payload_sha256=audit_payload_fingerprint(
            event_id=event_id,
            organization_id=context.organization_id,
            actor_id=context.actor_id,
            action=AuditAction.APPROVAL_DECIDED,
            resource_type=ResourceType.APPROVAL,
            resource_id=approval.approval_id,
            resource_evidence_sha256=decision_evidence,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=decided_at,
            correlation_id=context.correlation_id,
            policy_version=approval.policy.policy_version,
            previous_event_id=requested_event_id,
        ),
    )
    try:
        repository.append_approval_decision(decision, event)
    except ApprovalDecisionConflictError as exc:
        raced = repository.get_approval_decision_by_actor(
            context.organization_id,
            approval.approval_id,
            context.actor_id,
        )
        if raced is None or not _matches_decision_request(raced, payload):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This reviewer already submitted a different immutable decision.",
            ) from exc
        return _review_at(repository, proposal, datetime.now(UTC))
    return review


@app.post(
    "/v1/projects/{project_id}/prediction-designs/{plan_id}/preparations",
    response_model=PreparedDatasetManifest,
    status_code=status.HTTP_201_CREATED,
    tags=["preparations"],
)
def prepare_prediction_design(
    project_id: str,
    plan_id: str,
    idempotency_key: Annotated[
        str,
        Header(
            alias="Idempotency-Key",
            min_length=16,
            max_length=200,
            pattern=r"^[A-Za-z0-9._:-]+$",
        ),
    ],
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
    artifact_store: ArtifactStore = Depends(get_artifact_store),
) -> PreparedDatasetManifest:
    existing = repository.get_prepared_dataset_by_key(
        context.organization_id,
        project_id,
        idempotency_key,
    )
    if existing is not None:
        if existing.plan_id != plan_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The preparation idempotency key belongs to a different plan.",
            )

    proposal = _prediction_design_or_404(
        repository,
        context.organization_id,
        project_id,
        plan_id,
    )
    authorized_at = datetime.now(UTC)
    review = _review_at(repository, proposal, authorized_at)
    evidence = repository.get_snapshot_profile(
        context.organization_id,
        project_id,
        proposal.dataset_version_id,
    )
    if evidence is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The approved snapshot evidence is unavailable.",
        )
    service = PreparedDatasetService(artifact_store)
    try:
        manifest = service.execute(
            review=review,
            evidence=evidence,
            authorized_at=authorized_at,
            idempotency_key=idempotency_key,
        )
    except PreparationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "preparation_blocked", "blockers": exc.blockers},
        ) from exc
    except ArtifactConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Immutable preparation artifacts contain different evidence.",
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="A current approved prediction design is required.",
        ) from exc

    manifest_evidence = contract_fingerprint(manifest)
    event_id = idempotent_id("aud", manifest.preparation_run_id, "completed")
    previous_event_id = idempotent_id(
        "aud",
        review.decisions[-1].decision_id,
        "recorded",
    )
    event = AuditEvent(
        id=event_id,
        organization_id=context.organization_id,
        actor_id=manifest.created_by,
        action=AuditAction.PREPARATION_COMPLETED,
        resource_type=ResourceType.RUN,
        resource_id=manifest.preparation_run_id,
        resource_evidence_sha256=manifest_evidence,
        outcome=AuditOutcome.SUCCESS,
        occurred_at=manifest.created_at,
        correlation_id=context.correlation_id,
        reason_code=None,
        policy_version=service.version,
        previous_event_id=previous_event_id,
        payload_sha256=audit_payload_fingerprint(
            event_id=event_id,
            organization_id=context.organization_id,
            actor_id=manifest.created_by,
            action=AuditAction.PREPARATION_COMPLETED,
            resource_type=ResourceType.RUN,
            resource_id=manifest.preparation_run_id,
            resource_evidence_sha256=manifest_evidence,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=manifest.created_at,
            correlation_id=context.correlation_id,
            policy_version=service.version,
            previous_event_id=previous_event_id,
        ),
    )
    try:
        return repository.publish_prepared_dataset(
            manifest,
            event,
            idempotency_key,
        )
    except PreparedDatasetConflictError as exc:
        raced = repository.get_prepared_dataset_by_key(
            context.organization_id,
            project_id,
            idempotency_key,
        )
        if raced is None or raced != manifest:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The preparation idempotency key has different evidence.",
            ) from exc
        return raced


@app.get(
    "/v1/projects/{project_id}/preparations",
    response_model=list[PreparedDatasetManifest],
    tags=["preparations"],
)
def list_prepared_datasets(
    project_id: str,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> list[PreparedDatasetManifest]:
    if repository.get_project(context.organization_id, project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")
    return repository.list_prepared_datasets(context.organization_id, project_id)


@app.post(
    "/v1/projects/{project_id}/preparations/{preparation_run_id}/baseline",
    response_model=BaselineExperimentManifest,
    status_code=status.HTTP_201_CREATED,
    tags=["experiments"],
)
def train_baseline(
    project_id: str,
    preparation_run_id: str,
    idempotency_key: Annotated[
        str,
        Header(
            alias="Idempotency-Key",
            min_length=16,
            max_length=200,
            pattern=r"^[A-Za-z0-9._:-]+$",
        ),
    ],
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
    artifact_store: ArtifactStore = Depends(get_artifact_store),
    tracker: ExperimentTracker = Depends(get_experiment_tracker),
) -> BaselineExperimentManifest:
    prepared = repository.get_prepared_dataset(
        context.organization_id,
        project_id,
        preparation_run_id,
    )
    if prepared is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Prepared dataset not found.",
        )
    proposal = _prediction_design_or_404(
        repository,
        context.organization_id,
        project_id,
        prepared.plan_id,
    )
    authorized_at = datetime.now(UTC)
    review = _review_at(repository, proposal, authorized_at)
    retained = repository.get_baseline_by_preparation(
        context.organization_id,
        project_id,
        preparation_run_id,
    )
    service = LogisticBaselineService(artifact_store, tracker=tracker)
    try:
        manifest = service.execute(
            review=review,
            prepared=prepared,
            authorized_at=authorized_at,
            retained=retained,
        )
    except BaselineTrainingError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "baseline_training_blocked", "blockers": exc.blockers},
        ) from exc
    except ArtifactConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Immutable baseline artifacts contain different evidence.",
        ) from exc
    except ExperimentTrackingError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "experiment_tracking_failed", "blockers": [exc.code]},
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="A current approved prediction design is required.",
        ) from exc

    manifest_evidence = contract_fingerprint(manifest)
    event_id = idempotent_id("aud", manifest.experiment_id, "registered")
    previous_event_id = idempotent_id(
        "aud",
        prepared.preparation_run_id,
        "completed",
    )
    event = AuditEvent(
        id=event_id,
        organization_id=context.organization_id,
        actor_id=manifest.created_by,
        action=AuditAction.MODEL_REGISTERED,
        resource_type=ResourceType.MODEL_VERSION,
        resource_id=manifest.model_version_id,
        resource_evidence_sha256=manifest_evidence,
        outcome=AuditOutcome.SUCCESS,
        occurred_at=manifest.created_at,
        correlation_id=context.correlation_id,
        reason_code=None,
        policy_version=service.version,
        previous_event_id=previous_event_id,
        payload_sha256=audit_payload_fingerprint(
            event_id=event_id,
            organization_id=context.organization_id,
            actor_id=manifest.created_by,
            action=AuditAction.MODEL_REGISTERED,
            resource_type=ResourceType.MODEL_VERSION,
            resource_id=manifest.model_version_id,
            resource_evidence_sha256=manifest_evidence,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=manifest.created_at,
            correlation_id=context.correlation_id,
            policy_version=service.version,
            previous_event_id=previous_event_id,
        ),
    )
    try:
        return repository.publish_baseline_experiment(
            manifest,
            event,
            idempotency_key,
        )
    except BaselineExperimentConflictError as exc:
        raced = repository.get_baseline_by_preparation(
            context.organization_id,
            project_id,
            preparation_run_id,
        )
        if raced is None or raced != manifest:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The baseline idempotency key has different evidence.",
            ) from exc
        return raced


@app.get(
    "/v1/projects/{project_id}/baseline-experiments",
    response_model=list[BaselineExperimentManifest],
    tags=["experiments"],
)
def list_baseline_experiments(
    project_id: str,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> list[BaselineExperimentManifest]:
    if repository.get_project(context.organization_id, project_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found.",
        )
    return repository.list_baseline_experiments(context.organization_id, project_id)


@app.post(
    "/v1/projects/{project_id}/preparations/{preparation_run_id}/candidate",
    response_model=CandidateExperimentManifest,
    status_code=status.HTTP_201_CREATED,
    tags=["experiments"],
)
def train_candidate(
    project_id: str,
    preparation_run_id: str,
    idempotency_key: Annotated[
        str,
        Header(
            alias="Idempotency-Key",
            min_length=16,
            max_length=200,
            pattern=r"^[A-Za-z0-9._:-]+$",
        ),
    ],
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
    artifact_store: ArtifactStore = Depends(get_artifact_store),
    tracker: ExperimentTracker = Depends(get_experiment_tracker),
    trainer: CandidateTrainer = Depends(get_candidate_trainer),
) -> CandidateExperimentManifest:
    prepared = repository.get_prepared_dataset(
        context.organization_id,
        project_id,
        preparation_run_id,
    )
    if prepared is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Prepared dataset not found.",
        )
    baseline = repository.get_baseline_by_preparation(
        context.organization_id,
        project_id,
        preparation_run_id,
    )
    if baseline is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A frozen retained baseline is required before candidate training.",
        )
    proposal = _prediction_design_or_404(
        repository,
        context.organization_id,
        project_id,
        prepared.plan_id,
    )
    authorized_at = datetime.now(UTC)
    review = _review_at(repository, proposal, authorized_at)
    retained = repository.get_candidate_by_baseline(
        context.organization_id,
        project_id,
        baseline.experiment_id,
    )
    service = AutoGluonCandidateService(
        artifact_store,
        trainer,
        tracker=tracker,
    )
    try:
        manifest = service.execute(
            review=review,
            prepared=prepared,
            baseline=baseline,
            authorized_at=authorized_at,
            correlation_id=context.correlation_id,
            retained=retained,
        )
    except CandidateTrainingError as exc:
        runtime_failure = any(
            blocker.startswith("autogluon_") for blocker in exc.blockers
        )
        raise HTTPException(
            status_code=(
                status.HTTP_503_SERVICE_UNAVAILABLE
                if runtime_failure
                else status.HTTP_422_UNPROCESSABLE_CONTENT
            ),
            detail={"code": "candidate_training_blocked", "blockers": exc.blockers},
        ) from exc
    except ArtifactConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Immutable candidate artifacts contain different evidence.",
        ) from exc
    except ExperimentTrackingError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "experiment_tracking_failed", "blockers": [exc.code]},
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="A current approved prediction design is required.",
        ) from exc

    evidence_sha256 = contract_fingerprint(manifest)
    registered_event_id = idempotent_id("aud", manifest.experiment_id, "registered")
    previous_event_id = idempotent_id("aud", baseline.experiment_id, "registered")
    registered_event = AuditEvent(
        id=registered_event_id,
        organization_id=context.organization_id,
        actor_id=manifest.created_by,
        action=AuditAction.MODEL_REGISTERED,
        resource_type=ResourceType.MODEL_VERSION,
        resource_id=manifest.model_version_id,
        resource_evidence_sha256=evidence_sha256,
        outcome=AuditOutcome.SUCCESS,
        occurred_at=manifest.created_at,
        correlation_id=context.correlation_id,
        reason_code=None,
        policy_version=service.version,
        previous_event_id=previous_event_id,
        payload_sha256=audit_payload_fingerprint(
            event_id=registered_event_id,
            organization_id=context.organization_id,
            actor_id=manifest.created_by,
            action=AuditAction.MODEL_REGISTERED,
            resource_type=ResourceType.MODEL_VERSION,
            resource_id=manifest.model_version_id,
            resource_evidence_sha256=evidence_sha256,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=manifest.created_at,
            correlation_id=context.correlation_id,
            policy_version=service.version,
            previous_event_id=previous_event_id,
        ),
    )
    events = [registered_event]
    if manifest.approval_request is not None:
        nominated_event_id = idempotent_id(
            "aud",
            manifest.experiment_id,
            "nominated",
        )
        nominated_event = AuditEvent(
            id=nominated_event_id,
            organization_id=context.organization_id,
            actor_id=manifest.created_by,
            action=AuditAction.MODEL_NOMINATED,
            resource_type=ResourceType.MODEL_VERSION,
            resource_id=manifest.model_version_id,
            resource_evidence_sha256=evidence_sha256,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=manifest.created_at,
            correlation_id=context.correlation_id,
            reason_code=None,
            policy_version=service.version,
            previous_event_id=registered_event_id,
            payload_sha256=audit_payload_fingerprint(
                event_id=nominated_event_id,
                organization_id=context.organization_id,
                actor_id=manifest.created_by,
                action=AuditAction.MODEL_NOMINATED,
                resource_type=ResourceType.MODEL_VERSION,
                resource_id=manifest.model_version_id,
                resource_evidence_sha256=evidence_sha256,
                outcome=AuditOutcome.SUCCESS,
                occurred_at=manifest.created_at,
                correlation_id=context.correlation_id,
                policy_version=service.version,
                previous_event_id=registered_event_id,
            ),
        )
        approval = manifest.approval_request
        approval_event_id = idempotent_id("aud", approval.approval_id, "requested")
        approval_event = AuditEvent(
            id=approval_event_id,
            organization_id=context.organization_id,
            actor_id=approval.requested_by,
            action=AuditAction.APPROVAL_REQUESTED,
            resource_type=ResourceType.APPROVAL,
            resource_id=approval.approval_id,
            resource_evidence_sha256=manifest.approval_request_sha256,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=approval.requested_at,
            correlation_id=context.correlation_id,
            reason_code=None,
            policy_version=approval.policy.policy_version,
            previous_event_id=nominated_event_id,
            payload_sha256=audit_payload_fingerprint(
                event_id=approval_event_id,
                organization_id=context.organization_id,
                actor_id=approval.requested_by,
                action=AuditAction.APPROVAL_REQUESTED,
                resource_type=ResourceType.APPROVAL,
                resource_id=approval.approval_id,
                resource_evidence_sha256=manifest.approval_request_sha256,
                outcome=AuditOutcome.SUCCESS,
                occurred_at=approval.requested_at,
                correlation_id=context.correlation_id,
                policy_version=approval.policy.policy_version,
                previous_event_id=nominated_event_id,
            ),
        )
        events.extend([nominated_event, approval_event])
    try:
        return repository.publish_candidate_experiment(
            manifest,
            events,
            idempotency_key,
        )
    except CandidateExperimentConflictError as exc:
        raced = repository.get_candidate_by_baseline(
            context.organization_id,
            project_id,
            baseline.experiment_id,
        )
        if raced is None or raced != manifest:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The candidate idempotency key has different evidence.",
            ) from exc
        return raced


@app.get(
    "/v1/projects/{project_id}/candidate-experiments",
    response_model=list[CandidateExperimentManifest],
    tags=["experiments"],
)
def list_candidate_experiments(
    project_id: str,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> list[CandidateExperimentManifest]:
    if repository.get_project(context.organization_id, project_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found.",
        )
    return repository.list_candidate_experiments(context.organization_id, project_id)


def _candidate_experiment_or_404(
    repository: Repository,
    organization_id: str,
    project_id: str,
    experiment_id: str,
) -> CandidateExperimentManifest:
    candidate = repository.get_candidate_experiment(
        organization_id,
        project_id,
        experiment_id,
    )
    if candidate is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Candidate experiment not found.",
        )
    if (
        candidate.recommendation != CandidateRecommendation.NOMINATE
        or candidate.approval_request is None
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This experiment was not nominated for candidate acceptance.",
        )
    return candidate


def _candidate_acceptance_review_at(
    repository: Repository,
    candidate: CandidateExperimentManifest,
    evaluated_at: datetime,
) -> CandidateAcceptanceReview:
    assert candidate.approval_request is not None
    decisions = repository.list_approval_decisions(
        candidate.organization_id,
        candidate.approval_request.approval_id,
    )
    model_state = repository.get_model_version_state(
        candidate.organization_id,
        candidate.project_id,
        candidate.model_version_id,
    )
    if model_state is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Candidate model-version state evidence is missing.",
        )
    transition = repository.get_candidate_acceptance_transition(
        candidate.organization_id,
        candidate.project_id,
        candidate.model_version_id,
    )
    try:
        return build_candidate_acceptance_review(
            candidate=candidate,
            decisions=decisions,
            model_state=model_state,
            transition=transition,
            evaluated_at=evaluated_at,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Candidate acceptance evidence is inconsistent.",
        ) from exc


def _matches_candidate_decision_request(
    decision: ApprovalDecision,
    payload: CandidateAcceptanceDecisionRequest,
) -> bool:
    return (
        decision.decision == payload.decision
        and decision.actor_roles == payload.actor_roles
        and decision.rationale == payload.rationale
    )


@app.get(
    "/v1/projects/{project_id}/candidate-experiments/{experiment_id}/acceptance",
    response_model=CandidateAcceptanceReview,
    tags=["experiments"],
)
def get_candidate_acceptance_review(
    project_id: str,
    experiment_id: str,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> CandidateAcceptanceReview:
    candidate = _candidate_experiment_or_404(
        repository,
        context.organization_id,
        project_id,
        experiment_id,
    )
    return _candidate_acceptance_review_at(repository, candidate, datetime.now(UTC))


@app.post(
    "/v1/projects/{project_id}/candidate-experiments/{experiment_id}/acceptance/decisions",
    response_model=CandidateAcceptanceReview,
    status_code=status.HTTP_201_CREATED,
    tags=["experiments"],
)
def decide_candidate_acceptance(
    project_id: str,
    experiment_id: str,
    payload: CandidateAcceptanceDecisionRequest,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> CandidateAcceptanceReview:
    candidate = _candidate_experiment_or_404(
        repository,
        context.organization_id,
        project_id,
        experiment_id,
    )
    approval = candidate.approval_request
    assert approval is not None
    assert candidate.approval_request_sha256 is not None
    if not context.actor_id.startswith("usr_"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an authenticated human reviewer can decide this approval.",
        )

    existing = repository.get_approval_decision_by_actor(
        context.organization_id,
        approval.approval_id,
        context.actor_id,
    )
    if existing is not None:
        if not _matches_candidate_decision_request(existing, payload):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This reviewer already submitted a different immutable decision.",
            )
        return _candidate_acceptance_review_at(
            repository,
            candidate,
            datetime.now(UTC),
        )

    current_state = repository.get_model_version_state(
        context.organization_id,
        project_id,
        candidate.model_version_id,
    )
    if current_state != ModelVersionState.CANDIDATE:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Candidate acceptance has already reached a terminal state.",
        )

    decided_at = datetime.now(UTC)
    decision = ApprovalDecision(
        decision_id=idempotent_id("apd", approval.approval_id, context.actor_id),
        approval_id=approval.approval_id,
        organization_id=context.organization_id,
        project_id=project_id,
        decision=payload.decision,
        decided_by=context.actor_id,
        actor_roles=payload.actor_roles,
        decided_at=decided_at,
        rationale=payload.rationale,
        request_fingerprint=candidate.approval_request_sha256,
        correlation_id=context.correlation_id,
    )
    decisions = repository.list_approval_decisions(
        context.organization_id,
        approval.approval_id,
    )
    all_decisions = [*decisions, decision]
    try:
        evaluation = evaluate_approval(approval, all_decisions, decided_at)
        transition: CandidateAcceptanceTransition | None = None
        if evaluation.status in {ApprovalStatus.APPROVED, ApprovalStatus.REJECTED}:
            transition = create_candidate_acceptance_transition(
                transition_id=idempotent_id(
                    "mst",
                    candidate.model_version_id,
                    approval.approval_id,
                ),
                candidate=candidate,
                decisions=all_decisions,
                triggering_decision=decision,
            )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc

    decision_evidence = contract_fingerprint(decision)
    decision_event_id = idempotent_id("aud", decision.decision_id, "recorded")
    requested_event_id = idempotent_id("aud", approval.approval_id, "requested")
    decision_event = AuditEvent(
        id=decision_event_id,
        organization_id=context.organization_id,
        actor_id=context.actor_id,
        action=AuditAction.APPROVAL_DECIDED,
        resource_type=ResourceType.APPROVAL,
        resource_id=approval.approval_id,
        resource_evidence_sha256=decision_evidence,
        outcome=AuditOutcome.SUCCESS,
        occurred_at=decided_at,
        correlation_id=context.correlation_id,
        reason_code=None,
        policy_version=approval.policy.policy_version,
        previous_event_id=requested_event_id,
        payload_sha256=audit_payload_fingerprint(
            event_id=decision_event_id,
            organization_id=context.organization_id,
            actor_id=context.actor_id,
            action=AuditAction.APPROVAL_DECIDED,
            resource_type=ResourceType.APPROVAL,
            resource_id=approval.approval_id,
            resource_evidence_sha256=decision_evidence,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=decided_at,
            correlation_id=context.correlation_id,
            policy_version=approval.policy.policy_version,
            previous_event_id=requested_event_id,
        ),
    )
    transition_event = None
    if transition is not None:
        transition_evidence = contract_fingerprint(transition)
        transition_event_id = idempotent_id(
            "aud",
            transition.transition_id,
            "transitioned",
        )
        transition_action = (
            AuditAction.MODEL_ACCEPTED
            if transition.to_state == ModelVersionState.ACCEPTED
            else AuditAction.MODEL_REJECTED
        )
        transition_event = AuditEvent(
            id=transition_event_id,
            organization_id=context.organization_id,
            actor_id=context.actor_id,
            action=transition_action,
            resource_type=ResourceType.MODEL_VERSION,
            resource_id=candidate.model_version_id,
            resource_evidence_sha256=transition_evidence,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=decided_at,
            correlation_id=context.correlation_id,
            reason_code=None,
            policy_version=approval.policy.policy_version,
            previous_event_id=decision_event_id,
            payload_sha256=audit_payload_fingerprint(
                event_id=transition_event_id,
                organization_id=context.organization_id,
                actor_id=context.actor_id,
                action=transition_action,
                resource_type=ResourceType.MODEL_VERSION,
                resource_id=candidate.model_version_id,
                resource_evidence_sha256=transition_evidence,
                outcome=AuditOutcome.SUCCESS,
                occurred_at=decided_at,
                correlation_id=context.correlation_id,
                policy_version=approval.policy.policy_version,
                previous_event_id=decision_event_id,
            ),
        )
    try:
        repository.append_candidate_acceptance_decision(
            decision,
            decision_event,
            transition,
            transition_event,
        )
    except CandidateAcceptanceConflictError as exc:
        raced = repository.get_approval_decision_by_actor(
            context.organization_id,
            approval.approval_id,
            context.actor_id,
        )
        if raced is None or not _matches_candidate_decision_request(raced, payload):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Candidate acceptance was decided concurrently.",
            ) from exc
    return _candidate_acceptance_review_at(
        repository,
        candidate,
        datetime.now(UTC),
    )


@app.post(
    "/v1/projects/{project_id}/candidate-experiments/{experiment_id}/package",
    response_model=ModelPackageManifest,
    status_code=status.HTTP_201_CREATED,
    tags=["deployments"],
)
def package_accepted_candidate(
    project_id: str,
    experiment_id: str,
    idempotency_key: Annotated[
        str,
        Header(
            alias="Idempotency-Key",
            min_length=16,
            max_length=200,
            pattern=r"^[A-Za-z0-9._:-]+$",
        ),
    ],
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
    artifact_store: ArtifactStore = Depends(get_artifact_store),
    packager: ModelPackager = Depends(get_model_packager),
) -> ModelPackageManifest:
    candidate = _candidate_experiment_or_404(
        repository,
        context.organization_id,
        project_id,
        experiment_id,
    )
    model_state = repository.get_model_version_state(
        context.organization_id,
        project_id,
        candidate.model_version_id,
    )
    transition = repository.get_candidate_acceptance_transition(
        context.organization_id,
        project_id,
        candidate.model_version_id,
    )
    if model_state != ModelVersionState.ACCEPTED or transition is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only an authoritatively accepted candidate can be packaged.",
        )
    prepared = repository.get_prepared_dataset(
        context.organization_id,
        project_id,
        candidate.preparation_run_id,
    )
    if prepared is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The accepted candidate's prepared evidence is unavailable.",
        )
    retained = repository.get_model_package_by_model(
        context.organization_id,
        project_id,
        candidate.model_version_id,
    )
    service = BentoMLModelPackageService(artifact_store, packager)
    try:
        manifest = service.execute(
            candidate=candidate,
            acceptance_transition=transition,
            prepared=prepared,
            current_model_state=model_state,
            retained=retained,
        )
    except ModelPackagingError as exc:
        runtime_failure = any(
            blocker.startswith(("bentoml_", "autogluon_serving_", "autogluon_package_"))
            for blocker in exc.blockers
        )
        raise HTTPException(
            status_code=(
                status.HTTP_503_SERVICE_UNAVAILABLE
                if runtime_failure
                else status.HTTP_422_UNPROCESSABLE_CONTENT
            ),
            detail={"code": "model_packaging_blocked", "blockers": exc.blockers},
        ) from exc
    except ArtifactConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Immutable model-package artifacts contain different evidence.",
        ) from exc

    evidence_sha256 = contract_fingerprint(manifest)
    event_id = idempotent_id("aud", manifest.deployment_id, "packaged")
    previous_event_id = idempotent_id(
        "aud",
        transition.transition_id,
        "transitioned",
    )
    event = AuditEvent(
        id=event_id,
        organization_id=context.organization_id,
        actor_id=manifest.created_by,
        action=AuditAction.DEPLOYMENT_PACKAGED,
        resource_type=ResourceType.DEPLOYMENT,
        resource_id=manifest.deployment_id,
        resource_evidence_sha256=evidence_sha256,
        outcome=AuditOutcome.SUCCESS,
        occurred_at=manifest.created_at,
        correlation_id=context.correlation_id,
        reason_code=None,
        policy_version=service.version,
        previous_event_id=previous_event_id,
        payload_sha256=audit_payload_fingerprint(
            event_id=event_id,
            organization_id=context.organization_id,
            actor_id=manifest.created_by,
            action=AuditAction.DEPLOYMENT_PACKAGED,
            resource_type=ResourceType.DEPLOYMENT,
            resource_id=manifest.deployment_id,
            resource_evidence_sha256=evidence_sha256,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=manifest.created_at,
            correlation_id=context.correlation_id,
            policy_version=service.version,
            previous_event_id=previous_event_id,
        ),
    )
    try:
        return repository.publish_model_package(manifest, event, idempotency_key)
    except ModelPackageConflictError as exc:
        raced = repository.get_model_package_by_model(
            context.organization_id,
            project_id,
            candidate.model_version_id,
        )
        if raced is None or raced != manifest:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The model-package idempotency key has different evidence.",
            ) from exc
        return raced


@app.get(
    "/v1/projects/{project_id}/model-packages",
    response_model=list[ModelPackageManifest],
    tags=["deployments"],
)
def list_model_packages(
    project_id: str,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> list[ModelPackageManifest]:
    if repository.get_project(context.organization_id, project_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found.",
        )
    return repository.list_model_packages(context.organization_id, project_id)


def _batch_execution_coordinator(
    repository: Repository,
    artifact_store: ArtifactStore,
    runtime: BatchPredictionRuntime,
    orchestrator: BatchOrchestrator,
) -> BatchExecutionCoordinator:
    return BatchExecutionCoordinator(
        repository,
        artifact_store,
        runtime,
        orchestrator,
    )


@app.post(
    "/v1/projects/{project_id}/model-packages/{deployment_id}/batch-jobs",
    response_model=BatchPredictionJob,
    status_code=status.HTTP_201_CREATED,
    tags=["predictions"],
)
def submit_batch_job(
    project_id: str,
    deployment_id: str,
    body: Annotated[
        bytes,
        Body(media_type="text/csv", min_length=1, max_length=10_000_000),
    ],
    idempotency_key: Annotated[
        str,
        Header(
            alias="Idempotency-Key",
            min_length=16,
            max_length=200,
            pattern=r"^[A-Za-z0-9._:-]+$",
        ),
    ],
    entity_key_column: Annotated[str, Query(min_length=1, max_length=200)],
    event_time_column: Annotated[
        str | None,
        Query(min_length=1, max_length=200),
    ] = None,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
    artifact_store: ArtifactStore = Depends(get_artifact_store),
    runtime: BatchPredictionRuntime = Depends(get_batch_prediction_runtime),
    orchestrator: BatchOrchestrator = Depends(get_batch_orchestrator),
) -> BatchPredictionJob:
    package = repository.get_model_package(
        context.organization_id,
        project_id,
        deployment_id,
    )
    if package is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Validated model package not found.",
        )
    coordinator = _batch_execution_coordinator(
        repository,
        artifact_store,
        runtime,
        orchestrator,
    )
    try:
        return coordinator.submit(
            package=package,
            raw_csv=body,
            entity_key_column=entity_key_column,
            event_time_column=event_time_column,
            requested_by=context.actor_id,
            correlation_id=context.correlation_id,
            idempotency_key=idempotency_key,
        )
    except BatchPredictionError as exc:
        runtime_failure = any(
            blocker.startswith(("bentoml_", "autogluon_", "batch_package_artifact_"))
            for blocker in exc.blockers
        )
        raise HTTPException(
            status_code=(
                status.HTTP_503_SERVICE_UNAVAILABLE
                if runtime_failure
                else status.HTTP_422_UNPROCESSABLE_CONTENT
            ),
            detail={"code": "batch_prediction_blocked", "blockers": exc.blockers},
        ) from exc
    except ArtifactConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Immutable batch input contains different evidence.",
        ) from exc
    except BatchExecutionConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Durable batch execution contains conflicting evidence.",
        ) from exc


@app.get(
    "/v1/projects/{project_id}/batch-jobs",
    response_model=list[BatchPredictionJob],
    tags=["predictions"],
)
def list_batch_jobs(
    project_id: str,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
    artifact_store: ArtifactStore = Depends(get_artifact_store),
    runtime: BatchPredictionRuntime = Depends(get_batch_prediction_runtime),
    orchestrator: BatchOrchestrator = Depends(get_batch_orchestrator),
) -> list[BatchPredictionJob]:
    if repository.get_project(context.organization_id, project_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found.",
        )
    return _batch_execution_coordinator(
        repository,
        artifact_store,
        runtime,
        orchestrator,
    ).list_jobs(context.organization_id, project_id)


def _durable_batch_job_or_404(
    coordinator: BatchExecutionCoordinator,
    organization_id: str,
    project_id: str,
    batch_job_id: str,
) -> BatchPredictionJob:
    job = coordinator.get_job(organization_id, project_id, batch_job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Batch job not found.",
        )
    return job


@app.get(
    "/v1/projects/{project_id}/batch-jobs/{batch_job_id}",
    response_model=BatchPredictionJob,
    tags=["predictions"],
)
def get_batch_job(
    project_id: str,
    batch_job_id: str,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
    artifact_store: ArtifactStore = Depends(get_artifact_store),
    runtime: BatchPredictionRuntime = Depends(get_batch_prediction_runtime),
    orchestrator: BatchOrchestrator = Depends(get_batch_orchestrator),
) -> BatchPredictionJob:
    return _durable_batch_job_or_404(
        _batch_execution_coordinator(
            repository,
            artifact_store,
            runtime,
            orchestrator,
        ),
        context.organization_id,
        project_id,
        batch_job_id,
    )


def _batch_policy_http_error(exc: BatchExecutionPolicyError) -> HTTPException:
    return HTTPException(
        status_code=(
            status.HTTP_404_NOT_FOUND
            if exc.code in {"batch_job_not_found", "batch_attempt_not_found"}
            else status.HTTP_409_CONFLICT
        ),
        detail={"code": exc.code},
    )


@app.post(
    "/v1/projects/{project_id}/batch-jobs/{batch_job_id}/retry",
    response_model=BatchPredictionJob,
    tags=["predictions"],
)
def retry_batch_job(
    project_id: str,
    batch_job_id: str,
    payload: BatchRetryRequest,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
    artifact_store: ArtifactStore = Depends(get_artifact_store),
    runtime: BatchPredictionRuntime = Depends(get_batch_prediction_runtime),
    orchestrator: BatchOrchestrator = Depends(get_batch_orchestrator),
) -> BatchPredictionJob:
    try:
        return _batch_execution_coordinator(
            repository,
            artifact_store,
            runtime,
            orchestrator,
        ).retry(
            organization_id=context.organization_id,
            project_id=project_id,
            batch_job_id=batch_job_id,
            requested_by=context.actor_id,
            correlation_id=context.correlation_id,
            rationale=payload.rationale,
        )
    except BatchExecutionPolicyError as exc:
        raise _batch_policy_http_error(exc) from exc


@app.post(
    "/v1/projects/{project_id}/batch-jobs/{batch_job_id}/cancel",
    response_model=BatchPredictionJob,
    tags=["predictions"],
)
def cancel_batch_job(
    project_id: str,
    batch_job_id: str,
    payload: BatchCancellationRequest,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
    artifact_store: ArtifactStore = Depends(get_artifact_store),
    runtime: BatchPredictionRuntime = Depends(get_batch_prediction_runtime),
    orchestrator: BatchOrchestrator = Depends(get_batch_orchestrator),
) -> BatchPredictionJob:
    try:
        return _batch_execution_coordinator(
            repository,
            artifact_store,
            runtime,
            orchestrator,
        ).cancel(
            organization_id=context.organization_id,
            project_id=project_id,
            batch_job_id=batch_job_id,
            requested_by=context.actor_id,
            correlation_id=context.correlation_id,
            rationale=payload.rationale,
        )
    except BatchExecutionPolicyError as exc:
        raise _batch_policy_http_error(exc) from exc


@app.post(
    "/v1/projects/{project_id}/batch-jobs/{batch_job_id}/reconcile",
    response_model=BatchPredictionJob,
    tags=["predictions"],
)
def reconcile_batch_job(
    project_id: str,
    batch_job_id: str,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
    artifact_store: ArtifactStore = Depends(get_artifact_store),
    runtime: BatchPredictionRuntime = Depends(get_batch_prediction_runtime),
    orchestrator: BatchOrchestrator = Depends(get_batch_orchestrator),
) -> BatchPredictionJob:
    try:
        return _batch_execution_coordinator(
            repository,
            artifact_store,
            runtime,
            orchestrator,
        ).reconcile(
            organization_id=context.organization_id,
            project_id=project_id,
            batch_job_id=batch_job_id,
        )
    except BatchExecutionPolicyError as exc:
        raise _batch_policy_http_error(exc) from exc


@app.post(
    "/v1/projects/{project_id}/model-packages/{deployment_id}/batch-predictions",
    response_model=BatchPredictionManifest,
    status_code=status.HTTP_201_CREATED,
    tags=["predictions"],
)
def create_batch_prediction(
    project_id: str,
    deployment_id: str,
    body: Annotated[
        bytes,
        Body(media_type="text/csv", min_length=1, max_length=10_000_000),
    ],
    idempotency_key: Annotated[
        str,
        Header(
            alias="Idempotency-Key",
            min_length=16,
            max_length=200,
            pattern=r"^[A-Za-z0-9._:-]+$",
        ),
    ],
    entity_key_column: Annotated[str, Query(min_length=1, max_length=200)],
    event_time_column: Annotated[
        str | None,
        Query(min_length=1, max_length=200),
    ] = None,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
    artifact_store: ArtifactStore = Depends(get_artifact_store),
    runtime: BatchPredictionRuntime = Depends(get_batch_prediction_runtime),
) -> BatchPredictionManifest:
    package = repository.get_model_package(
        context.organization_id,
        project_id,
        deployment_id,
    )
    if package is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Validated model package not found.",
        )
    retained = repository.get_batch_prediction_by_key(
        context.organization_id,
        project_id,
        idempotency_key,
    )
    submitted_at = datetime.now(UTC)
    service = BatchPredictionService(artifact_store, runtime)
    try:
        manifest = service.execute(
            package=package,
            raw_csv=body,
            entity_key_column=entity_key_column,
            event_time_column=event_time_column,
            requested_by=context.actor_id,
            submitted_at=submitted_at,
            correlation_id=context.correlation_id,
            idempotency_key=idempotency_key,
            retained=retained,
        )
    except BatchPredictionError as exc:
        runtime_failure = any(
            blocker.startswith(("bentoml_", "autogluon_", "batch_package_artifact_"))
            for blocker in exc.blockers
        )
        raise HTTPException(
            status_code=(
                status.HTTP_503_SERVICE_UNAVAILABLE
                if runtime_failure
                else status.HTTP_422_UNPROCESSABLE_CONTENT
            ),
            detail={"code": "batch_prediction_blocked", "blockers": exc.blockers},
        ) from exc
    except ArtifactConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Immutable batch-prediction artifacts contain different evidence.",
        ) from exc

    evidence_sha256 = contract_fingerprint(manifest)
    event_id = idempotent_id("aud", manifest.batch_job_id, "completed")
    previous_event_id = idempotent_id("aud", package.deployment_id, "packaged")
    event = AuditEvent(
        id=event_id,
        organization_id=context.organization_id,
        actor_id=manifest.executed_by,
        action=AuditAction.BATCH_PREDICTION_COMPLETED,
        resource_type=ResourceType.RUN,
        resource_id=manifest.batch_job_id,
        resource_evidence_sha256=evidence_sha256,
        outcome=AuditOutcome.SUCCESS,
        occurred_at=manifest.completed_at,
        correlation_id=context.correlation_id,
        reason_code=None,
        policy_version=service.version,
        previous_event_id=previous_event_id,
        payload_sha256=audit_payload_fingerprint(
            event_id=event_id,
            organization_id=context.organization_id,
            actor_id=manifest.executed_by,
            action=AuditAction.BATCH_PREDICTION_COMPLETED,
            resource_type=ResourceType.RUN,
            resource_id=manifest.batch_job_id,
            resource_evidence_sha256=evidence_sha256,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=manifest.completed_at,
            correlation_id=context.correlation_id,
            policy_version=service.version,
            previous_event_id=previous_event_id,
        ),
    )
    try:
        return repository.publish_batch_prediction(manifest, event)
    except BatchPredictionConflictError as exc:
        raced = repository.get_batch_prediction_by_key(
            context.organization_id,
            project_id,
            idempotency_key,
        )
        if raced is None or raced != manifest:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The batch-prediction idempotency key has different evidence.",
            ) from exc
        return raced


@app.get(
    "/v1/projects/{project_id}/batch-predictions",
    response_model=list[BatchPredictionManifest],
    tags=["predictions"],
)
def list_batch_predictions(
    project_id: str,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> list[BatchPredictionManifest]:
    if repository.get_project(context.organization_id, project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")
    return repository.list_batch_predictions(context.organization_id, project_id)


def _batch_prediction_or_404(
    repository: Repository,
    organization_id: str,
    project_id: str,
    batch_job_id: str,
) -> BatchPredictionManifest:
    manifest = repository.get_batch_prediction(
        organization_id,
        project_id,
        batch_job_id,
    )
    if manifest is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Batch prediction not found.",
        )
    return manifest


@app.get(
    "/v1/projects/{project_id}/batch-predictions/{batch_job_id}",
    response_model=BatchPredictionManifest,
    tags=["predictions"],
)
def get_batch_prediction(
    project_id: str,
    batch_job_id: str,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> BatchPredictionManifest:
    return _batch_prediction_or_404(
        repository,
        context.organization_id,
        project_id,
        batch_job_id,
    )


@app.get(
    "/v1/projects/{project_id}/batch-predictions/{batch_job_id}/download",
    response_class=Response,
    tags=["predictions"],
)
def download_batch_prediction(
    project_id: str,
    batch_job_id: str,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
    artifact_store: ArtifactStore = Depends(get_artifact_store),
) -> Response:
    manifest = _batch_prediction_or_404(
        repository,
        context.organization_id,
        project_id,
        batch_job_id,
    )
    try:
        content = read_batch_prediction_output(artifact_store, manifest)
    except BatchPredictionError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "batch_output_unavailable", "blockers": exc.blockers},
        ) from exc
    return Response(
        content=content,
        media_type="application/vnd.apache.parquet",
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": (
                f'attachment; filename="{batch_job_id}-predictions.parquet"'
            ),
            "X-Content-Type-Options": "nosniff",
        },
    )


def _latest_success_event_id(
    repository: Repository,
    organization_id: str,
    action: AuditAction,
    resource_id: str,
) -> str | None:
    matches = [
        item
        for item in repository.list_audit_events(organization_id)
        if item.action == action
        and item.resource_id == resource_id
        and item.outcome == AuditOutcome.SUCCESS
    ]
    return max(matches, key=lambda item: (item.occurred_at, item.id)).id if matches else None


def _monitoring_success_event(
    *,
    event_id: str,
    organization_id: str,
    actor_id: str,
    action: AuditAction,
    resource_type: ResourceType,
    resource_id: str,
    evidence_sha256: str,
    occurred_at: datetime,
    correlation_id: str,
    policy_version: str,
    previous_event_id: str | None,
) -> AuditEvent:
    return AuditEvent(
        id=event_id,
        organization_id=organization_id,
        actor_id=actor_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        resource_evidence_sha256=evidence_sha256,
        outcome=AuditOutcome.SUCCESS,
        occurred_at=occurred_at,
        correlation_id=correlation_id,
        policy_version=policy_version,
        previous_event_id=previous_event_id,
        payload_sha256=audit_payload_fingerprint(
            event_id=event_id,
            organization_id=organization_id,
            actor_id=actor_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            resource_evidence_sha256=evidence_sha256,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=occurred_at,
            correlation_id=correlation_id,
            policy_version=policy_version,
            previous_event_id=previous_event_id,
        ),
    )


@app.post(
    "/v1/projects/{project_id}/batch-predictions/{batch_job_id}/labels",
    response_model=DelayedLabelBatchManifest,
    status_code=status.HTTP_201_CREATED,
    tags=["monitoring"],
)
def ingest_delayed_labels(
    project_id: str,
    batch_job_id: str,
    body: Annotated[
        bytes,
        Body(media_type="text/csv", min_length=1, max_length=5_000_000),
    ],
    idempotency_key: Annotated[
        str,
        Header(
            alias="Idempotency-Key",
            min_length=16,
            max_length=200,
            pattern=r"^[A-Za-z0-9._:-]+$",
        ),
    ],
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
    artifact_store: ArtifactStore = Depends(get_artifact_store),
) -> DelayedLabelBatchManifest:
    prediction = _batch_prediction_or_404(
        repository,
        context.organization_id,
        project_id,
        batch_job_id,
    )
    retained = repository.get_delayed_label_batch_by_key(
        context.organization_id,
        project_id,
        idempotency_key,
    )
    existing_batches = repository.list_delayed_label_batches_for_prediction(
        context.organization_id,
        project_id,
        batch_job_id,
    )
    service = DelayedLabelService(artifact_store)
    try:
        publication = service.ingest(
            prediction=prediction,
            raw_csv=body,
            requested_by=context.actor_id,
            correlation_id=context.correlation_id,
            idempotency_key=idempotency_key,
            retained=retained,
            existing_batches=existing_batches,
        )
    except MonitoringError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "delayed_labels_blocked", "blockers": exc.blockers},
        ) from exc
    except ArtifactConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Immutable label artifacts contain different evidence.",
        ) from exc
    manifest = publication.manifest
    evidence = contract_fingerprint(manifest)
    event_id = idempotent_id("aud", manifest.label_batch_id, "ingested")
    event = _monitoring_success_event(
        event_id=event_id,
        organization_id=context.organization_id,
        actor_id=manifest.created_by,
        action=AuditAction.LABEL_BATCH_INGESTED,
        resource_type=ResourceType.LABEL_BATCH,
        resource_id=manifest.label_batch_id,
        evidence_sha256=evidence,
        occurred_at=manifest.received_at,
        correlation_id=context.correlation_id,
        policy_version=service.version,
        previous_event_id=(
            idempotent_id(
                "aud",
                manifest.previous_label_batch_id,
                "ingested",
            )
            if manifest.previous_label_batch_id is not None
            else _latest_success_event_id(
                repository,
                context.organization_id,
                AuditAction.BATCH_PREDICTION_COMPLETED,
                prediction.batch_job_id,
            )
        ),
    )
    try:
        return repository.publish_delayed_label_batch(
            manifest,
            event,
            publication.prediction_membership_sha256s,
        )
    except DelayedLabelConflictError as exc:
        raced = repository.get_delayed_label_batch_by_key(
            context.organization_id,
            project_id,
            idempotency_key,
        )
        if raced != manifest:
            ArtifactRetentionService(artifact_store).register_delayed_label_publication_race(
                repository=repository,
                manifest=manifest,
                correlation_id=context.correlation_id,
                previous_event_id=event.previous_event_id,
            )
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "The label increment overlaps retained evidence or raced with "
                    "another publication. Reload and submit only still-unlabeled IDs."
                ),
            ) from exc
        return raced


@app.get(
    "/v1/projects/{project_id}/label-batches",
    response_model=list[DelayedLabelBatchManifest],
    tags=["monitoring"],
)
def list_delayed_label_batches(
    project_id: str,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> list[DelayedLabelBatchManifest]:
    if repository.get_project(context.organization_id, project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")
    return repository.list_delayed_label_batches(context.organization_id, project_id)


@app.get(
    "/v1/projects/{project_id}/label-batches/{label_batch_id}",
    response_model=DelayedLabelBatchManifest,
    tags=["monitoring"],
)
def get_delayed_label_batch(
    project_id: str,
    label_batch_id: str,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> DelayedLabelBatchManifest:
    manifest = repository.get_delayed_label_batch(
        context.organization_id,
        project_id,
        label_batch_id,
    )
    if manifest is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Label batch not found.")
    return manifest


@app.post(
    "/v1/projects/{project_id}/label-batches/{label_batch_id}/monitoring-reports",
    response_model=MonitoringReportManifest,
    status_code=status.HTTP_201_CREATED,
    tags=["monitoring"],
)
def create_monitoring_report(
    project_id: str,
    label_batch_id: str,
    idempotency_key: Annotated[
        str,
        Header(
            alias="Idempotency-Key",
            min_length=16,
            max_length=200,
            pattern=r"^[A-Za-z0-9._:-]+$",
        ),
    ],
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
    artifact_store: ArtifactStore = Depends(get_artifact_store),
    engine: MonitoringEngine = Depends(get_monitoring_engine),
) -> MonitoringReportManifest:
    labels = repository.get_delayed_label_batch(
        context.organization_id,
        project_id,
        label_batch_id,
    )
    if labels is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Label batch not found.")
    prediction = _batch_prediction_or_404(
        repository,
        context.organization_id,
        project_id,
        labels.batch_job_id,
    )
    package = repository.get_model_package(
        context.organization_id,
        project_id,
        labels.deployment_id,
    )
    if package is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Model package evidence is unavailable.")
    prepared = repository.get_prepared_dataset(
        context.organization_id,
        project_id,
        package.preparation_run_id,
    )
    if prepared is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Prepared reference evidence is unavailable.")
    design = repository.get_prediction_design(
        context.organization_id,
        project_id,
        package.plan_id,
    )
    if design is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Approved monitoring policy is unavailable.")
    label_batches = [
        item
        for item in repository.list_delayed_label_batches_for_prediction(
            context.organization_id,
            project_id,
            labels.batch_job_id,
        )
        if item.sequence_number <= labels.sequence_number
    ]
    retained = repository.get_monitoring_report_by_key(
        context.organization_id,
        project_id,
        idempotency_key,
    )
    service = MonitoringReportService(artifact_store, engine)
    try:
        manifest = service.create(
            prediction=prediction,
            label_batches=label_batches,
            package=package,
            prepared=prepared,
            plan=design.plan,
            requested_by=context.actor_id,
            correlation_id=context.correlation_id,
            idempotency_key=idempotency_key,
            retained=retained,
        )
    except MonitoringError as exc:
        runtime_failure = any(item.startswith("evidently_") for item in exc.blockers)
        raise HTTPException(
            status_code=(
                status.HTTP_503_SERVICE_UNAVAILABLE
                if runtime_failure
                else status.HTTP_422_UNPROCESSABLE_CONTENT
            ),
            detail={"code": "monitoring_report_blocked", "blockers": exc.blockers},
        ) from exc
    except ArtifactConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Immutable monitoring artifacts contain different evidence.",
        ) from exc
    evidence = contract_fingerprint(manifest)
    event_id = idempotent_id("aud", manifest.monitoring_report_id, "created")
    event = _monitoring_success_event(
        event_id=event_id,
        organization_id=context.organization_id,
        actor_id=manifest.created_by,
        action=AuditAction.MONITORING_REPORT_CREATED,
        resource_type=ResourceType.MONITORING_WINDOW,
        resource_id=manifest.monitoring_report_id,
        evidence_sha256=evidence,
        occurred_at=manifest.created_at,
        correlation_id=context.correlation_id,
        policy_version=service.version,
        previous_event_id=idempotent_id("aud", labels.label_batch_id, "ingested"),
    )
    try:
        return repository.publish_monitoring_report(manifest, event)
    except MonitoringReportConflictError as exc:
        raced = repository.get_monitoring_report_by_key(
            context.organization_id,
            project_id,
            idempotency_key,
        )
        if raced != manifest:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Monitoring report contains conflicting evidence.",
            ) from exc
        return raced


@app.get(
    "/v1/projects/{project_id}/monitoring-reports",
    response_model=list[MonitoringReportManifest],
    tags=["monitoring"],
)
def list_monitoring_reports(
    project_id: str,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> list[MonitoringReportManifest]:
    if repository.get_project(context.organization_id, project_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")
    return repository.list_monitoring_reports(context.organization_id, project_id)


@app.get(
    "/v1/projects/{project_id}/monitoring-reports/{monitoring_report_id}",
    response_model=MonitoringReportManifest,
    tags=["monitoring"],
)
def get_monitoring_report(
    project_id: str,
    monitoring_report_id: str,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> MonitoringReportManifest:
    manifest = repository.get_monitoring_report(
        context.organization_id,
        project_id,
        monitoring_report_id,
    )
    if manifest is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Monitoring report not found.")
    return manifest


@app.post(
    "/v1/projects/{project_id}/monitoring-reports/{monitoring_report_id}/alert-evaluations",
    response_model=MonitoringAlertEvaluationManifest,
    status_code=status.HTTP_201_CREATED,
    tags=["monitoring"],
)
def create_monitoring_alert_evaluation(
    project_id: str,
    monitoring_report_id: str,
    idempotency_key: Annotated[
        str,
        Header(
            alias="Idempotency-Key",
            min_length=16,
            max_length=200,
            pattern=r"^[A-Za-z0-9._:-]+$",
        ),
    ],
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> MonitoringAlertEvaluationManifest:
    report = repository.get_monitoring_report(
        context.organization_id,
        project_id,
        monitoring_report_id,
    )
    if report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Monitoring report not found.",
        )
    design = repository.get_prediction_design(
        context.organization_id,
        project_id,
        report.plan_id,
    )
    if design is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Approved monitoring policy is unavailable.",
        )
    retained = repository.get_monitoring_alert_evaluation_by_key(
        context.organization_id,
        project_id,
        idempotency_key,
    )
    service = MonitoringAlertService()
    try:
        manifest = service.evaluate(
            report=report,
            design=design,
            requested_by=context.actor_id,
            correlation_id=context.correlation_id,
            idempotency_key=idempotency_key,
            retained=retained,
        )
    except MonitoringAlertError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "monitoring_alert_evaluation_blocked",
                "blockers": exc.blockers,
            },
        ) from exc

    evidence = contract_fingerprint(manifest)
    evaluation_event_id = idempotent_id(
        "aud",
        manifest.evaluation_id,
        "evaluated",
    )
    events = [
        _monitoring_success_event(
            event_id=evaluation_event_id,
            organization_id=context.organization_id,
            actor_id=manifest.created_by,
            action=AuditAction.MONITORING_ALERTS_EVALUATED,
            resource_type=ResourceType.MONITORING_EVALUATION,
            resource_id=manifest.evaluation_id,
            evidence_sha256=evidence,
            occurred_at=manifest.evaluated_at,
            correlation_id=context.correlation_id,
            policy_version=service.version,
            previous_event_id=idempotent_id(
                "aud",
                report.monitoring_report_id,
                "created",
            ),
        )
    ]
    proposal = manifest.retraining_proposal
    if proposal is not None:
        proposal_event_id = idempotent_id(
            "aud",
            proposal.proposal_id,
            "created",
        )
        events.append(
            _monitoring_success_event(
                event_id=proposal_event_id,
                organization_id=context.organization_id,
                actor_id=proposal.created_by,
                action=AuditAction.RETRAINING_PROPOSAL_CREATED,
                resource_type=ResourceType.RETRAINING_PROPOSAL,
                resource_id=proposal.proposal_id,
                evidence_sha256=manifest.retraining_proposal_sha256 or "",
                occurred_at=proposal.created_at,
                correlation_id=context.correlation_id,
                policy_version=service.version,
                previous_event_id=evaluation_event_id,
            )
        )
        approval = proposal.approval_request
        events.append(
            _monitoring_success_event(
                event_id=idempotent_id("aud", approval.approval_id, "requested"),
                organization_id=context.organization_id,
                actor_id=approval.requested_by,
                action=AuditAction.APPROVAL_REQUESTED,
                resource_type=ResourceType.APPROVAL,
                resource_id=approval.approval_id,
                evidence_sha256=proposal.approval_request_sha256,
                occurred_at=approval.requested_at,
                correlation_id=context.correlation_id,
                policy_version=approval.policy.policy_version,
                previous_event_id=proposal_event_id,
            )
        )
    try:
        return repository.publish_monitoring_alert_evaluation(manifest, events)
    except MonitoringAlertConflictError as exc:
        raced = repository.get_monitoring_alert_evaluation_by_key(
            context.organization_id,
            project_id,
            idempotency_key,
        )
        if raced != manifest:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Monitoring alert evaluation contains conflicting evidence.",
            ) from exc
        return raced


@app.get(
    "/v1/projects/{project_id}/monitoring-alert-evaluations",
    response_model=list[MonitoringAlertEvaluationManifest],
    tags=["monitoring"],
)
def list_monitoring_alert_evaluations(
    project_id: str,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> list[MonitoringAlertEvaluationManifest]:
    if repository.get_project(context.organization_id, project_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found.",
        )
    return repository.list_monitoring_alert_evaluations(
        context.organization_id,
        project_id,
    )


@app.get(
    "/v1/projects/{project_id}/monitoring-alert-evaluations/{evaluation_id}",
    response_model=MonitoringAlertEvaluationManifest,
    tags=["monitoring"],
)
def get_monitoring_alert_evaluation(
    project_id: str,
    evaluation_id: str,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> MonitoringAlertEvaluationManifest:
    manifest = repository.get_monitoring_alert_evaluation(
        context.organization_id,
        project_id,
        evaluation_id,
    )
    if manifest is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Monitoring alert evaluation not found.",
        )
    return manifest


def _retraining_evaluation_or_404(
    repository: Repository,
    organization_id: str,
    project_id: str,
    proposal_id: str,
) -> MonitoringAlertEvaluationManifest:
    evaluation = repository.get_monitoring_alert_evaluation_by_proposal(
        organization_id,
        project_id,
        proposal_id,
    )
    if evaluation is None or evaluation.retraining_proposal is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Retraining proposal not found.",
        )
    return evaluation


def _retraining_review_at(
    repository: Repository,
    evaluation: MonitoringAlertEvaluationManifest,
    evaluated_at: datetime,
) -> RetrainingProposalReview:
    proposal = evaluation.retraining_proposal
    assert proposal is not None
    design = repository.get_prediction_design(
        evaluation.organization_id,
        evaluation.project_id,
        evaluation.plan_id,
    )
    report = repository.get_monitoring_report(
        evaluation.organization_id,
        evaluation.project_id,
        evaluation.monitoring_report_id,
    )
    if design is None or report is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Retraining comparison evidence is unavailable.",
        )
    decisions = repository.list_approval_decisions(
        evaluation.organization_id,
        proposal.approval_request.approval_id,
    )
    try:
        return build_retraining_proposal_review(
            alert_evaluation=evaluation,
            monitoring_report=report,
            plan=design.plan,
            decisions=decisions,
            evaluated_at=evaluated_at,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Retraining proposal evidence is inconsistent.",
        ) from exc


def _matches_retraining_decision_request(
    decision: ApprovalDecision,
    payload: RetrainingProposalDecisionRequest,
) -> bool:
    return (
        decision.decision == payload.decision
        and decision.actor_roles == payload.actor_roles
        and decision.rationale == payload.rationale
    )


@app.get(
    "/v1/projects/{project_id}/retraining-proposals",
    response_model=list[RetrainingProposalReview],
    tags=["monitoring"],
)
def list_retraining_proposal_reviews(
    project_id: str,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> list[RetrainingProposalReview]:
    if repository.get_project(context.organization_id, project_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found.",
        )
    evaluated_at = datetime.now(UTC)
    return [
        _retraining_review_at(repository, item, evaluated_at)
        for item in repository.list_monitoring_alert_evaluations(
            context.organization_id,
            project_id,
        )
        if item.retraining_proposal is not None
    ]


@app.get(
    "/v1/projects/{project_id}/retraining-proposals/{proposal_id}",
    response_model=RetrainingProposalReview,
    tags=["monitoring"],
)
def get_retraining_proposal_review(
    project_id: str,
    proposal_id: str,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> RetrainingProposalReview:
    evaluation = _retraining_evaluation_or_404(
        repository,
        context.organization_id,
        project_id,
        proposal_id,
    )
    return _retraining_review_at(repository, evaluation, datetime.now(UTC))


@app.post(
    "/v1/projects/{project_id}/retraining-proposals/{proposal_id}/decisions",
    response_model=RetrainingProposalReview,
    status_code=status.HTTP_201_CREATED,
    tags=["monitoring"],
)
def decide_retraining_proposal(
    project_id: str,
    proposal_id: str,
    payload: RetrainingProposalDecisionRequest,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> RetrainingProposalReview:
    evaluation = _retraining_evaluation_or_404(
        repository,
        context.organization_id,
        project_id,
        proposal_id,
    )
    proposal = evaluation.retraining_proposal
    assert proposal is not None
    approval = proposal.approval_request
    if not context.actor_id.startswith("usr_"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an authenticated human reviewer can decide this approval.",
        )
    existing = repository.get_approval_decision_by_actor(
        context.organization_id,
        approval.approval_id,
        context.actor_id,
    )
    if existing is not None:
        if not _matches_retraining_decision_request(existing, payload):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This reviewer already submitted a different immutable decision.",
            )
        return _retraining_review_at(repository, evaluation, datetime.now(UTC))

    current = _retraining_review_at(repository, evaluation, datetime.now(UTC))
    if current.approval_evaluation.status != ApprovalStatus.PENDING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Retraining proposal review has already reached a terminal outcome.",
        )
    decided_at = datetime.now(UTC)
    decision = ApprovalDecision(
        decision_id=idempotent_id("apd", approval.approval_id, context.actor_id),
        approval_id=approval.approval_id,
        organization_id=context.organization_id,
        project_id=project_id,
        decision=payload.decision,
        decided_by=context.actor_id,
        actor_roles=payload.actor_roles,
        decided_at=decided_at,
        rationale=payload.rationale,
        request_fingerprint=proposal.approval_request_sha256,
        correlation_id=context.correlation_id,
    )
    report = repository.get_monitoring_report(
        context.organization_id,
        project_id,
        evaluation.monitoring_report_id,
    )
    if report is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Retraining comparison evidence is unavailable.",
        )
    design = _prediction_design_or_404(
        repository,
        context.organization_id,
        project_id,
        evaluation.plan_id,
    )
    try:
        build_retraining_proposal_review(
            alert_evaluation=evaluation,
            monitoring_report=report,
            plan=design.plan,
            decisions=[*current.decisions, decision],
            evaluated_at=decided_at,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    decision_evidence = contract_fingerprint(decision)
    event_id = idempotent_id("aud", decision.decision_id, "recorded")
    previous_event_id = idempotent_id("aud", approval.approval_id, "requested")
    event = _monitoring_success_event(
        event_id=event_id,
        organization_id=context.organization_id,
        actor_id=context.actor_id,
        action=AuditAction.APPROVAL_DECIDED,
        resource_type=ResourceType.APPROVAL,
        resource_id=approval.approval_id,
        evidence_sha256=decision_evidence,
        occurred_at=decided_at,
        correlation_id=context.correlation_id,
        policy_version=approval.policy.policy_version,
        previous_event_id=previous_event_id,
    )
    try:
        repository.append_approval_decision(decision, event)
    except ApprovalDecisionConflictError as exc:
        raced = repository.get_approval_decision_by_actor(
            context.organization_id,
            approval.approval_id,
            context.actor_id,
        )
        if raced is None or not _matches_retraining_decision_request(raced, payload):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This reviewer already submitted a different immutable decision.",
            ) from exc
    return _retraining_review_at(repository, evaluation, datetime.now(UTC))


def _retraining_comparison_inputs(
    repository: Repository,
    organization_id: str,
    project_id: str,
    evaluation: MonitoringAlertEvaluationManifest,
) -> tuple[
    ModelPackageManifest,
    PreparedDatasetManifest,
    BatchPredictionManifest,
    MonitoringReportManifest,
    list[DelayedLabelBatchManifest],
]:
    report = repository.get_monitoring_report(
        organization_id,
        project_id,
        evaluation.monitoring_report_id,
    )
    package = (
        repository.get_model_package(
            organization_id,
            project_id,
            report.deployment_id,
        )
        if report is not None
        else None
    )
    prepared = (
        repository.get_prepared_dataset(
            organization_id,
            project_id,
            package.preparation_run_id,
        )
        if package is not None
        else None
    )
    prediction = (
        repository.get_batch_prediction(
            organization_id,
            project_id,
            report.batch_job_id,
        )
        if report is not None
        else None
    )
    labels = (
        repository.list_delayed_label_batches_for_prediction(
            organization_id,
            project_id,
            report.batch_job_id,
        )
        if report is not None
        else []
    )
    if (
        report is None
        or package is None
        or prepared is None
        or prediction is None
        or not labels
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Retraining execution evidence is unavailable.",
        )
    return package, prepared, prediction, report, labels


@app.post(
    "/v1/projects/{project_id}/retraining-proposals/{proposal_id}/comparisons",
    response_model=RetrainingCandidateComparisonManifest,
    status_code=status.HTTP_201_CREATED,
    tags=["monitoring"],
)
def execute_retraining_comparison(
    project_id: str,
    proposal_id: str,
    payload: RetrainingExecutionRequest,
    idempotency_key: Annotated[
        str,
        Header(
            alias="Idempotency-Key",
            min_length=16,
            max_length=200,
            pattern=r"^[A-Za-z0-9._:-]+$",
        ),
    ],
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
    artifact_store: ArtifactStore = Depends(get_artifact_store),
    trainer: CandidateTrainer = Depends(get_candidate_trainer),
) -> RetrainingCandidateComparisonManifest:
    evaluation = _retraining_evaluation_or_404(
        repository,
        context.organization_id,
        project_id,
        proposal_id,
    )
    requested_at = datetime.now(UTC)
    review = _retraining_review_at(repository, evaluation, requested_at)
    design = _prediction_design_or_404(
        repository,
        context.organization_id,
        project_id,
        evaluation.plan_id,
    )
    package, prepared, prediction, report, labels = _retraining_comparison_inputs(
        repository,
        context.organization_id,
        project_id,
        evaluation,
    )
    retained = repository.get_retraining_comparison_by_key(
        context.organization_id,
        project_id,
        idempotency_key,
    ) or repository.get_retraining_comparison_by_proposal(
        context.organization_id,
        project_id,
        proposal_id,
    )
    service = RetrainingExecutionService(artifact_store, trainer)
    try:
        manifest = service.execute(
            review=review,
            request=payload,
            plan=design.plan,
            prepared=prepared,
            package=package,
            prediction=prediction,
            report=report,
            label_batches=labels,
            requested_by=context.actor_id,
            requested_at=requested_at,
            correlation_id=context.correlation_id,
            idempotency_key=idempotency_key,
            retained=retained,
        )
    except RetrainingExecutionError as exc:
        if "retraining_execution_retry_mismatch" in exc.blockers:
            error_status = status.HTTP_409_CONFLICT
        elif any(
            blocker in {
                "retraining_execution_not_authorized",
                "retraining_requester_cannot_authorize",
                "retraining_review_authorizer_must_be_distinct",
            }
            for blocker in exc.blockers
        ):
            error_status = status.HTTP_403_FORBIDDEN
        elif any(
            blocker.startswith(("autogluon_", "candidate_"))
            for blocker in exc.blockers
        ):
            error_status = status.HTTP_503_SERVICE_UNAVAILABLE
        else:
            error_status = status.HTTP_422_UNPROCESSABLE_CONTENT
        raise HTTPException(
            status_code=error_status,
            detail={
                "code": "retraining_comparison_blocked",
                "blockers": exc.blockers,
            },
        ) from exc
    except ArtifactConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Immutable retraining-comparison artifacts contain different evidence."
            ),
        ) from exc

    authorization = manifest.authorization
    authorization_event_id = idempotent_id(
        "aud",
        authorization.authorization_id,
        "authorized",
    )
    previous_event_id = idempotent_id(
        "aud",
        authorization.approval_decision_ids[-1],
        "recorded",
    )
    authorization_event = _monitoring_success_event(
        event_id=authorization_event_id,
        organization_id=context.organization_id,
        actor_id=authorization.requested_by,
        action=AuditAction.RETRAINING_EXECUTION_AUTHORIZED,
        resource_type=ResourceType.RUN,
        resource_id=manifest.execution_run_id,
        evidence_sha256=manifest.authorization_sha256,
        occurred_at=authorization.requested_at,
        correlation_id=authorization.correlation_id,
        policy_version=service.version,
        previous_event_id=previous_event_id,
    )
    comparison_event = _monitoring_success_event(
        event_id=idempotent_id("aud", manifest.comparison_id, "completed"),
        organization_id=context.organization_id,
        actor_id=manifest.created_by,
        action=AuditAction.RETRAINING_COMPARISON_COMPLETED,
        resource_type=ResourceType.RUN,
        resource_id=manifest.execution_run_id,
        evidence_sha256=contract_fingerprint(manifest),
        occurred_at=manifest.created_at,
        correlation_id=authorization.correlation_id,
        policy_version=service.version,
        previous_event_id=authorization_event_id,
    )
    try:
        return repository.publish_retraining_comparison(
            manifest,
            [authorization_event, comparison_event],
        )
    except RetrainingComparisonConflictError as exc:
        raced = repository.get_retraining_comparison_by_proposal(
            context.organization_id,
            project_id,
            proposal_id,
        )
        if raced is None or raced != manifest:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "The retraining proposal already has different comparison evidence."
                ),
            ) from exc
        return raced


@app.get(
    "/v1/projects/{project_id}/retraining-comparisons",
    response_model=list[RetrainingCandidateComparisonManifest],
    tags=["monitoring"],
)
def list_retraining_comparisons(
    project_id: str,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> list[RetrainingCandidateComparisonManifest]:
    if repository.get_project(context.organization_id, project_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found.",
        )
    return repository.list_retraining_comparisons(
        context.organization_id,
        project_id,
    )


@app.get(
    "/v1/projects/{project_id}/retraining-comparisons/{comparison_id}",
    response_model=RetrainingCandidateComparisonManifest,
    tags=["monitoring"],
)
def get_retraining_comparison(
    project_id: str,
    comparison_id: str,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> RetrainingCandidateComparisonManifest:
    manifest = repository.get_retraining_comparison(
        context.organization_id,
        project_id,
        comparison_id,
    )
    if manifest is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Retraining comparison not found.",
        )
    return manifest


def _retrained_candidate_or_404(
    repository: Repository,
    organization_id: str,
    project_id: str,
    comparison_id: str,
) -> RetrainedChallengerCandidate:
    candidate = repository.get_retrained_candidate_by_comparison(
        organization_id,
        project_id,
        comparison_id,
    )
    if candidate is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Retrained challenger has not been nominated for acceptance.",
        )
    return candidate


def _retrained_candidate_review_at(
    repository: Repository,
    candidate: RetrainedChallengerCandidate,
    evaluated_at: datetime,
) -> RetrainedCandidateAcceptanceReview:
    approval = candidate.approval_request
    decisions = repository.list_approval_decisions(
        candidate.organization_id,
        approval.approval_id,
    )
    model_state = repository.get_model_version_state(
        candidate.organization_id,
        candidate.project_id,
        candidate.model_version_id,
    )
    if model_state is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Retrained candidate model-version state evidence is missing.",
        )
    transition = repository.get_retrained_candidate_acceptance_transition(
        candidate.organization_id,
        candidate.project_id,
        candidate.model_version_id,
    )
    try:
        return build_retrained_candidate_acceptance_review(
            candidate=candidate,
            decisions=decisions,
            model_state=model_state,
            transition=transition,
            evaluated_at=evaluated_at,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Retrained candidate acceptance evidence is inconsistent.",
        ) from exc


@app.post(
    "/v1/projects/{project_id}/retraining-comparisons/{comparison_id}/candidate",
    response_model=RetrainedChallengerCandidate,
    status_code=status.HTTP_201_CREATED,
    tags=["monitoring"],
)
def nominate_retrained_challenger(
    project_id: str,
    comparison_id: str,
    payload: RetrainedChallengerNominationRequest,
    idempotency_key: Annotated[
        str,
        Header(
            alias="Idempotency-Key",
            min_length=16,
            max_length=200,
            pattern=r"^[A-Za-z0-9._:-]+$",
        ),
    ],
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> RetrainedChallengerCandidate:
    comparison = repository.get_retraining_comparison(
        context.organization_id,
        project_id,
        comparison_id,
    )
    if comparison is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Retraining comparison not found.",
        )
    retained = repository.get_retrained_candidate_by_key(
        context.organization_id,
        project_id,
        idempotency_key,
    ) or repository.get_retrained_candidate_by_comparison(
        context.organization_id,
        project_id,
        comparison_id,
    )
    requested_at = datetime.now(UTC)
    service = RetrainingAcceptanceService()
    try:
        candidate = service.nominate(
            comparison=comparison,
            request=payload,
            requested_by=context.actor_id,
            requested_at=requested_at,
            correlation_id=context.correlation_id,
            idempotency_key=idempotency_key,
            retained=retained,
        )
    except RetrainingAcceptanceError as exc:
        forbidden = {
            "retrained_candidate_human_requester_required",
            "retrained_candidate_execution_authorizer_required",
            "retrained_candidate_operations_role_required",
        }
        raise HTTPException(
            status_code=(
                status.HTTP_403_FORBIDDEN
                if forbidden.intersection(exc.blockers)
                else status.HTTP_409_CONFLICT
                if "retrained_candidate_nomination_retry_mismatch" in exc.blockers
                else status.HTTP_422_UNPROCESSABLE_CONTENT
            ),
            detail={
                "code": "retrained_candidate_nomination_blocked",
                "blockers": exc.blockers,
            },
        ) from exc
    if retained is not None:
        return candidate

    evidence_sha256 = contract_fingerprint(candidate)
    comparison_event_id = idempotent_id("aud", comparison.comparison_id, "completed")
    registered_event_id = idempotent_id("aud", candidate.candidate_id, "registered")
    registered_event = _monitoring_success_event(
        event_id=registered_event_id,
        organization_id=context.organization_id,
        actor_id=candidate.created_by,
        action=AuditAction.MODEL_REGISTERED,
        resource_type=ResourceType.MODEL_VERSION,
        resource_id=candidate.model_version_id,
        evidence_sha256=evidence_sha256,
        occurred_at=candidate.created_at,
        correlation_id=context.correlation_id,
        policy_version=service.version,
        previous_event_id=comparison_event_id,
    )
    nominated_event_id = idempotent_id("aud", candidate.candidate_id, "nominated")
    nominated_event = _monitoring_success_event(
        event_id=nominated_event_id,
        organization_id=context.organization_id,
        actor_id=context.actor_id,
        action=AuditAction.MODEL_NOMINATED,
        resource_type=ResourceType.MODEL_VERSION,
        resource_id=candidate.model_version_id,
        evidence_sha256=evidence_sha256,
        occurred_at=candidate.created_at,
        correlation_id=context.correlation_id,
        policy_version=service.version,
        previous_event_id=registered_event_id,
    )
    approval = candidate.approval_request
    approval_event = _monitoring_success_event(
        event_id=idempotent_id("aud", approval.approval_id, "requested"),
        organization_id=context.organization_id,
        actor_id=approval.requested_by,
        action=AuditAction.APPROVAL_REQUESTED,
        resource_type=ResourceType.APPROVAL,
        resource_id=approval.approval_id,
        evidence_sha256=candidate.approval_request_sha256,
        occurred_at=approval.requested_at,
        correlation_id=context.correlation_id,
        policy_version=approval.policy.policy_version,
        previous_event_id=nominated_event_id,
    )
    try:
        return repository.publish_retrained_candidate(
            candidate,
            [registered_event, nominated_event, approval_event],
        )
    except RetrainedCandidateConflictError as exc:
        raced = repository.get_retrained_candidate_by_comparison(
            context.organization_id,
            project_id,
            comparison_id,
        )
        if raced is None or raced != candidate:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The retrained challenger already has different nomination evidence.",
            ) from exc
        return raced


@app.get(
    "/v1/projects/{project_id}/retraining-comparisons/{comparison_id}/candidate/acceptance",
    response_model=RetrainedCandidateAcceptanceReview,
    tags=["monitoring"],
)
def get_retrained_candidate_acceptance(
    project_id: str,
    comparison_id: str,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> RetrainedCandidateAcceptanceReview:
    candidate = _retrained_candidate_or_404(
        repository,
        context.organization_id,
        project_id,
        comparison_id,
    )
    return _retrained_candidate_review_at(repository, candidate, datetime.now(UTC))


@app.post(
    "/v1/projects/{project_id}/retraining-comparisons/{comparison_id}/candidate/acceptance/decisions",
    response_model=RetrainedCandidateAcceptanceReview,
    status_code=status.HTTP_201_CREATED,
    tags=["monitoring"],
)
def decide_retrained_candidate_acceptance(
    project_id: str,
    comparison_id: str,
    payload: CandidateAcceptanceDecisionRequest,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> RetrainedCandidateAcceptanceReview:
    candidate = _retrained_candidate_or_404(
        repository,
        context.organization_id,
        project_id,
        comparison_id,
    )
    approval = candidate.approval_request
    if not context.actor_id.startswith("usr_"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an authenticated human reviewer can decide this approval.",
        )
    existing = repository.get_approval_decision_by_actor(
        context.organization_id,
        approval.approval_id,
        context.actor_id,
    )
    if existing is not None:
        if not _matches_candidate_decision_request(existing, payload):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This reviewer already submitted a different immutable decision.",
            )
        return _retrained_candidate_review_at(
            repository, candidate, datetime.now(UTC)
        )
    if repository.get_model_version_state(
        context.organization_id,
        project_id,
        candidate.model_version_id,
    ) != ModelVersionState.CANDIDATE:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Retrained candidate acceptance has reached a terminal state.",
        )
    decided_at = datetime.now(UTC)
    decision = ApprovalDecision(
        decision_id=idempotent_id("apd", approval.approval_id, context.actor_id),
        approval_id=approval.approval_id,
        organization_id=context.organization_id,
        project_id=project_id,
        decision=payload.decision,
        decided_by=context.actor_id,
        actor_roles=payload.actor_roles,
        decided_at=decided_at,
        rationale=payload.rationale,
        request_fingerprint=candidate.approval_request_sha256,
        correlation_id=context.correlation_id,
    )
    decisions = repository.list_approval_decisions(
        context.organization_id,
        approval.approval_id,
    )
    all_decisions = [*decisions, decision]
    try:
        evaluation = evaluate_approval(approval, all_decisions, decided_at)
        transition: RetrainedCandidateAcceptanceTransition | None = None
        if evaluation.status in {ApprovalStatus.APPROVED, ApprovalStatus.REJECTED}:
            transition = create_retrained_candidate_acceptance_transition(
                transition_id=idempotent_id(
                    "mst", candidate.model_version_id, approval.approval_id
                ),
                candidate=candidate,
                decisions=all_decisions,
                triggering_decision=decision,
            )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

    decision_event_id = idempotent_id("aud", decision.decision_id, "recorded")
    decision_event = _monitoring_success_event(
        event_id=decision_event_id,
        organization_id=context.organization_id,
        actor_id=context.actor_id,
        action=AuditAction.APPROVAL_DECIDED,
        resource_type=ResourceType.APPROVAL,
        resource_id=approval.approval_id,
        evidence_sha256=contract_fingerprint(decision),
        occurred_at=decided_at,
        correlation_id=context.correlation_id,
        policy_version=approval.policy.policy_version,
        previous_event_id=idempotent_id("aud", approval.approval_id, "requested"),
    )
    transition_event = None
    if transition is not None:
        action = (
            AuditAction.MODEL_ACCEPTED
            if transition.to_state == ModelVersionState.ACCEPTED
            else AuditAction.MODEL_REJECTED
        )
        transition_event = _monitoring_success_event(
            event_id=idempotent_id("aud", transition.transition_id, "transitioned"),
            organization_id=context.organization_id,
            actor_id=context.actor_id,
            action=action,
            resource_type=ResourceType.MODEL_VERSION,
            resource_id=candidate.model_version_id,
            evidence_sha256=contract_fingerprint(transition),
            occurred_at=decided_at,
            correlation_id=context.correlation_id,
            policy_version=approval.policy.policy_version,
            previous_event_id=decision_event_id,
        )
    try:
        repository.append_retrained_candidate_acceptance_decision(
            decision,
            decision_event,
            transition,
            transition_event,
        )
    except RetrainedCandidateConflictError as exc:
        raced = repository.get_approval_decision_by_actor(
            context.organization_id,
            approval.approval_id,
            context.actor_id,
        )
        if raced is None or not _matches_candidate_decision_request(raced, payload):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Retrained candidate acceptance was decided concurrently.",
            ) from exc
    return _retrained_candidate_review_at(repository, candidate, datetime.now(UTC))


@app.post(
    "/v1/projects/{project_id}/retraining-comparisons/{comparison_id}/candidate/package",
    response_model=RetrainedModelPackageManifest,
    status_code=status.HTTP_201_CREATED,
    tags=["deployments"],
)
def package_accepted_retrained_candidate(
    project_id: str,
    comparison_id: str,
    idempotency_key: Annotated[
        str,
        Header(
            alias="Idempotency-Key",
            min_length=16,
            max_length=200,
            pattern=r"^[A-Za-z0-9._:-]+$",
        ),
    ],
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
    artifact_store: ArtifactStore = Depends(get_artifact_store),
    packager: ModelPackager = Depends(get_model_packager),
) -> RetrainedModelPackageManifest:
    candidate = _retrained_candidate_or_404(
        repository,
        context.organization_id,
        project_id,
        comparison_id,
    )
    model_state = repository.get_model_version_state(
        context.organization_id,
        project_id,
        candidate.model_version_id,
    )
    transition = repository.get_retrained_candidate_acceptance_transition(
        context.organization_id,
        project_id,
        candidate.model_version_id,
    )
    if model_state != ModelVersionState.ACCEPTED or transition is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only an authoritatively accepted retrained candidate can be packaged.",
        )
    comparison = candidate.comparison
    prepared = repository.get_prepared_dataset(
        context.organization_id,
        project_id,
        comparison.preparation_run_id,
    )
    incumbent = repository.get_model_package(
        context.organization_id,
        project_id,
        comparison.incumbent_deployment_id,
    )
    if prepared is None or incumbent is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The retrained candidate's frozen package lineage is unavailable.",
        )
    retained = repository.get_retrained_model_package_by_model(
        context.organization_id,
        project_id,
        candidate.model_version_id,
    )
    service = RetrainedBentoMLModelPackageService(artifact_store, packager)
    try:
        manifest = service.execute(
            candidate=candidate,
            acceptance_transition=transition,
            incumbent_package=incumbent,
            prepared=prepared,
            current_model_state=model_state,
            retained=retained,
        )
    except ModelPackagingError as exc:
        runtime_failure = any(
            blocker.startswith(
                ("bentoml_", "autogluon_serving_", "autogluon_package_")
            )
            for blocker in exc.blockers
        )
        raise HTTPException(
            status_code=(
                status.HTTP_503_SERVICE_UNAVAILABLE
                if runtime_failure
                else status.HTTP_422_UNPROCESSABLE_CONTENT
            ),
            detail={
                "code": "retrained_model_packaging_blocked",
                "blockers": exc.blockers,
            },
        ) from exc
    except ArtifactConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Immutable retrained-package artifacts contain different evidence.",
        ) from exc

    evidence_sha256 = contract_fingerprint(manifest)
    event_id = idempotent_id("aud", manifest.deployment_id, "packaged")
    previous_event_id = idempotent_id(
        "aud",
        transition.transition_id,
        "transitioned",
    )
    event = AuditEvent(
        id=event_id,
        organization_id=context.organization_id,
        actor_id=manifest.created_by,
        action=AuditAction.DEPLOYMENT_PACKAGED,
        resource_type=ResourceType.DEPLOYMENT,
        resource_id=manifest.deployment_id,
        resource_evidence_sha256=evidence_sha256,
        outcome=AuditOutcome.SUCCESS,
        occurred_at=manifest.created_at,
        correlation_id=context.correlation_id,
        reason_code=None,
        policy_version=service.version,
        previous_event_id=previous_event_id,
        payload_sha256=audit_payload_fingerprint(
            event_id=event_id,
            organization_id=context.organization_id,
            actor_id=manifest.created_by,
            action=AuditAction.DEPLOYMENT_PACKAGED,
            resource_type=ResourceType.DEPLOYMENT,
            resource_id=manifest.deployment_id,
            resource_evidence_sha256=evidence_sha256,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=manifest.created_at,
            correlation_id=context.correlation_id,
            policy_version=service.version,
            previous_event_id=previous_event_id,
        ),
    )
    try:
        return repository.publish_retrained_model_package(
            manifest,
            event,
            idempotency_key,
        )
    except RetrainedModelPackageConflictError as exc:
        raced = repository.get_retrained_model_package_by_model(
            context.organization_id,
            project_id,
            candidate.model_version_id,
        )
        if raced is None or raced != manifest:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The retrained model package contains conflicting evidence.",
            ) from exc
        return raced


@app.get(
    "/v1/projects/{project_id}/retrained-model-packages",
    response_model=list[RetrainedModelPackageManifest],
    tags=["deployments"],
)
def list_retrained_model_packages(
    project_id: str,
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> list[RetrainedModelPackageManifest]:
    if repository.get_project(context.organization_id, project_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found.",
        )
    return repository.list_retrained_model_packages(
        context.organization_id,
        project_id,
    )


@app.get("/v1/audit-events", response_model=list[AuditEvent], tags=["audit"])
def list_audit_events(
    context: RequestContext = Depends(get_request_context),
    repository: Repository = Depends(get_repository),
) -> list[AuditEvent]:
    return repository.list_audit_events(context.organization_id)
