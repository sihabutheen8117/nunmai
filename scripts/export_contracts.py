"""Export JSON Schemas from the authoritative Pydantic contracts."""

import json
from pathlib import Path

from nunmai_contracts.pipeline_plan import PipelinePlan
from nunmai_contracts.artifact_retention import (
    ArtifactOrphanCandidate,
    ArtifactOrphanResolution,
    ArtifactSweepReport,
)
from nunmai_contracts.baseline import BaselineExperimentManifest
from nunmai_contracts.batch_prediction import BatchPredictionManifest
from nunmai_contracts.batch_execution import (
    BatchAttemptTransition,
    BatchOrchestrationCommand,
    BatchOrchestrationHandle,
    BatchPredictionJob,
    BatchPredictionSubmission,
)
from nunmai_contracts.candidate import CandidateExperimentManifest
from nunmai_contracts.candidate_acceptance import (
    CandidateAcceptanceDecisionRequest,
    CandidateAcceptanceReview,
    CandidateAcceptanceTransition,
)
from nunmai_contracts.model_package import ModelPackageManifest
from nunmai_contracts.retrained_model_package import RetrainedModelPackageManifest
from nunmai_contracts.monitoring import (
    DelayedLabelBatchManifest,
    MonitoringReportManifest,
)
from nunmai_contracts.monitoring_alert import (
    MonitoringAlertEvaluationManifest,
    RetrainingProposal,
)
from nunmai_contracts.retraining_review import (
    RetrainingCandidateComparisonRequirements,
    RetrainingProposalDecisionRequest,
    RetrainingProposalReview,
)
from nunmai_contracts.retraining_execution import (
    RetrainingCandidateComparisonManifest,
    RetrainingExecutionAuthorization,
    RetrainingExecutionRequest,
    SharedWindowModelMetrics,
)
from nunmai_contracts.retraining_acceptance import (
    RetrainedCandidateAcceptanceReview,
    RetrainedCandidateAcceptanceTransition,
    RetrainedChallengerCandidate,
    RetrainedChallengerNominationRequest,
)
from nunmai_contracts.profile import SnapshotProfileResult, TabularProfile
from nunmai_contracts.prepared_dataset import PreparedDatasetManifest
from nunmai_contracts.prediction_design import (
    PredictionDesignDecisionRequest,
    PredictionDesignProposal,
    PredictionDesignRequest,
    PredictionDesignReview,
)
from nunmai_contracts.governance import (
    ApprovalDecision,
    ApprovalEvaluation,
    ApprovalRequest,
    AuditEventContract,
    ChampionAliasChange,
    ChampionPromotionCommand,
)
from nunmai_contracts.environment_topology import EnvironmentTopology
from nunmai_contracts.data_classification import (
    DataClassificationManifest,
    DataHandlingDecision,
    DataHandlingRequest,
)
from nunmai_contracts.benchmark import BenchmarkDefinition, BenchmarkReport
from nunmai_contracts.source_snapshot import (
    ConnectionTestResult,
    DiscoveryResult,
    SnapshotManifest,
    SnapshotPlan,
    SnapshotRequest,
    SourceContract,
)


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    schemas = {
        "artifact-orphan-candidate-v1.schema.json": ArtifactOrphanCandidate,
        "artifact-orphan-resolution-v1.schema.json": ArtifactOrphanResolution,
        "artifact-sweep-report-v1.schema.json": ArtifactSweepReport,
        "approval-decision-v1.schema.json": ApprovalDecision,
        "approval-evaluation-v1.schema.json": ApprovalEvaluation,
        "approval-request-v1.schema.json": ApprovalRequest,
        "audit-event-v1.schema.json": AuditEventContract,
        "baseline-experiment-manifest-v1.schema.json": BaselineExperimentManifest,
        "batch-prediction-manifest-v1.schema.json": BatchPredictionManifest,
        "batch-attempt-transition-v1.schema.json": BatchAttemptTransition,
        "batch-orchestration-command-v1.schema.json": BatchOrchestrationCommand,
        "batch-orchestration-handle-v1.schema.json": BatchOrchestrationHandle,
        "batch-prediction-job-v1.schema.json": BatchPredictionJob,
        "batch-prediction-submission-v1.schema.json": BatchPredictionSubmission,
        "candidate-experiment-manifest-v1.schema.json": CandidateExperimentManifest,
        "candidate-acceptance-decision-request-v1.schema.json": CandidateAcceptanceDecisionRequest,
        "candidate-acceptance-review-v1.schema.json": CandidateAcceptanceReview,
        "candidate-acceptance-transition-v1.schema.json": CandidateAcceptanceTransition,
        "model-package-manifest-v1.schema.json": ModelPackageManifest,
        "retrained-model-package-manifest-v1.schema.json": RetrainedModelPackageManifest,
        "delayed-label-batch-manifest-v1.schema.json": DelayedLabelBatchManifest,
        "monitoring-report-manifest-v1.schema.json": MonitoringReportManifest,
        "monitoring-alert-evaluation-manifest-v1.schema.json": MonitoringAlertEvaluationManifest,
        "retraining-proposal-v1.schema.json": RetrainingProposal,
        "retraining-candidate-comparison-requirements-v1.schema.json": RetrainingCandidateComparisonRequirements,
        "retraining-proposal-decision-request-v1.schema.json": RetrainingProposalDecisionRequest,
        "retraining-proposal-review-v1.schema.json": RetrainingProposalReview,
        "retraining-execution-request-v1.schema.json": RetrainingExecutionRequest,
        "retraining-execution-authorization-v1.schema.json": RetrainingExecutionAuthorization,
        "retraining-shared-window-model-metrics-v1.schema.json": SharedWindowModelMetrics,
        "retraining-candidate-comparison-manifest-v1.schema.json": RetrainingCandidateComparisonManifest,
        "retrained-challenger-nomination-request-v1.schema.json": RetrainedChallengerNominationRequest,
        "retrained-challenger-candidate-v1.schema.json": RetrainedChallengerCandidate,
        "retrained-candidate-acceptance-review-v1.schema.json": RetrainedCandidateAcceptanceReview,
        "retrained-candidate-acceptance-transition-v1.schema.json": RetrainedCandidateAcceptanceTransition,
        "benchmark-definition-v1.schema.json": BenchmarkDefinition,
        "benchmark-report-v1.schema.json": BenchmarkReport,
        "champion-alias-change-v1.schema.json": ChampionAliasChange,
        "champion-promotion-command-v1.schema.json": ChampionPromotionCommand,
        "connection-test-result-v1.schema.json": ConnectionTestResult,
        "data-classification-manifest-v1.schema.json": DataClassificationManifest,
        "data-handling-decision-v1.schema.json": DataHandlingDecision,
        "data-handling-request-v1.schema.json": DataHandlingRequest,
        "discovery-result-v1.schema.json": DiscoveryResult,
        "environment-topology-v1.schema.json": EnvironmentTopology,
        "pipeline-plan-v1.schema.json": PipelinePlan,
        "prepared-dataset-manifest-v1.schema.json": PreparedDatasetManifest,
        "prediction-design-proposal-v1.schema.json": PredictionDesignProposal,
        "prediction-design-decision-request-v1.schema.json": PredictionDesignDecisionRequest,
        "prediction-design-request-v1.schema.json": PredictionDesignRequest,
        "prediction-design-review-v1.schema.json": PredictionDesignReview,
        "snapshot-profile-result-v1.schema.json": SnapshotProfileResult,
        "snapshot-manifest-v1.schema.json": SnapshotManifest,
        "snapshot-plan-v1.schema.json": SnapshotPlan,
        "snapshot-request-v1.schema.json": SnapshotRequest,
        "source-contract-v1.schema.json": SourceContract,
        "tabular-profile-v1.schema.json": TabularProfile,
    }
    output_directory = root / "contracts" / "jsonschema"
    output_directory.mkdir(parents=True, exist_ok=True)
    for filename, model in schemas.items():
        output = output_directory / filename
        output.write_text(
            json.dumps(model.model_json_schema(), indent=2) + "\n",
            encoding="utf-8",
        )
        print(output)


if __name__ == "__main__":
    main()
