"""Stable contracts shared by Nunmai control-plane and workers."""

from nunmai_contracts.identifiers import new_id
from nunmai_contracts.governance import ApprovalRequest, AuditEventContract
from nunmai_contracts.environment_topology import EnvironmentTopology
from nunmai_contracts.data_classification import (
    DataClassificationManifest,
    DataHandlingRequest,
)
from nunmai_contracts.benchmark import BenchmarkDefinition, BenchmarkReport
from nunmai_contracts.baseline import BaselineExperimentManifest
from nunmai_contracts.artifact_retention import (
    ArtifactOrphanCandidate,
    ArtifactOrphanResolution,
    ArtifactSweepReport,
)
from nunmai_contracts.candidate import CandidateExperimentManifest
from nunmai_contracts.candidate_acceptance import (
    CandidateAcceptanceDecisionRequest,
    CandidateAcceptanceReview,
    CandidateAcceptanceTransition,
)
from nunmai_contracts.model_package import ModelPackageManifest
from nunmai_contracts.retrained_model_package import RetrainedModelPackageManifest
from nunmai_contracts.batch_prediction import BatchPredictionManifest
from nunmai_contracts.batch_execution import BatchPredictionJob
from nunmai_contracts.monitoring_alert import MonitoringAlertEvaluationManifest
from nunmai_contracts.retraining_review import RetrainingProposalReview
from nunmai_contracts.retraining_execution import (
    RetrainingCandidateComparisonManifest,
)
from nunmai_contracts.retraining_acceptance import (
    RetrainedCandidateAcceptanceReview,
    RetrainedCandidateAcceptanceTransition,
    RetrainedChallengerCandidate,
    RetrainedChallengerNominationRequest,
)
from nunmai_contracts.pipeline_plan import PipelinePlan
from nunmai_contracts.profile import SnapshotProfileResult, TabularProfile
from nunmai_contracts.prepared_dataset import PreparedDatasetManifest
from nunmai_contracts.prediction_design import (
    PredictionDesignDecisionRequest,
    PredictionDesignProposal,
    PredictionDesignRequest,
    PredictionDesignReview,
)
from nunmai_contracts.source_snapshot import SnapshotManifest, SnapshotRequest

__all__ = [
    "ApprovalRequest",
    "AuditEventContract",
    "ArtifactOrphanCandidate",
    "ArtifactOrphanResolution",
    "ArtifactSweepReport",
    "BaselineExperimentManifest",
    "CandidateExperimentManifest",
    "CandidateAcceptanceDecisionRequest",
    "CandidateAcceptanceReview",
    "CandidateAcceptanceTransition",
    "ModelPackageManifest",
    "RetrainedModelPackageManifest",
    "BatchPredictionManifest",
    "BatchPredictionJob",
    "MonitoringAlertEvaluationManifest",
    "RetrainingProposalReview",
    "RetrainingCandidateComparisonManifest",
    "RetrainedCandidateAcceptanceReview",
    "RetrainedCandidateAcceptanceTransition",
    "RetrainedChallengerCandidate",
    "RetrainedChallengerNominationRequest",
    "BenchmarkDefinition",
    "BenchmarkReport",
    "DataClassificationManifest",
    "DataHandlingRequest",
    "EnvironmentTopology",
    "PipelinePlan",
    "PreparedDatasetManifest",
    "PredictionDesignProposal",
    "PredictionDesignDecisionRequest",
    "PredictionDesignRequest",
    "PredictionDesignReview",
    "SnapshotManifest",
    "SnapshotProfileResult",
    "SnapshotRequest",
    "TabularProfile",
    "new_id",
]
