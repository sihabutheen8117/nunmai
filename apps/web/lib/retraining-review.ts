import type { components } from "@nunmai/api-contracts";

type Review = components["schemas"]["RetrainingProposalReview"];
type CompletedComparison = components["schemas"]["RetrainingCandidateComparisonManifest"];
type CandidateAcceptance = components["schemas"]["RetrainedCandidateAcceptanceReview"];

export type RetrainingDecision = "approve" | "reject";

export interface RetrainingReviewWorkspace {
  projectId: string;
  proposals: Array<{
    createdAt: string;
    disposition: string;
    proposalId: string;
  }>;
  selected: null | {
    alerts: Array<{
      metric: string;
      observedValue: number;
      severity: "warning" | "critical";
      threshold: number;
    }>;
    approval: {
      expiresAt: string;
      requestedAt: string;
      requestedBy: string;
      status: "approved" | "expired" | "pending" | "rejected";
    };
    authority: {
      automaticExecution: false;
      candidateAcceptance: false;
      promotion: false;
      traffic: false;
      training: false;
    };
    candidateComparisonRequested: boolean;
    candidateAcceptance: null | {
      candidateId: string;
      decisions: Array<{
        decidedAt: string;
        decidedBy: string;
        decision: RetrainingDecision;
        rationale: string;
      }>;
      expiresAt: string;
      modelState: "accepted" | "candidate" | "rejected";
      modelVersionId: string;
      packagingAuthorized: false;
      promotionAuthorized: false;
      requestedAt: string;
      requestedBy: string;
      status: "approved" | "expired" | "pending" | "rejected";
      trafficAuthorized: false;
    };
    comparison: {
      comparisonPlanId: string;
      comparisonWindowId: string;
      incumbentModelVersionId: string;
      maximumInferenceLatencyMs: number;
      minimumLabelCoverage: number;
      minimumLabeledRowCount: number;
      primaryMetric: string;
      requiredMaterialityThreshold: number;
      requiredMetrics: string[];
      requiresBaselineImprovement: boolean;
      requiresCalibration: boolean;
      requiresCandidateAcceptance: true;
      requiresExplanations: boolean;
      requiresProductionPromotion: true;
      requiresSharedEvaluationWindow: true;
    };
    completedComparison: null | {
      absoluteImprovement: number;
      authorizedAt: string;
      authorizedBy: string;
      calibrationPassed: boolean;
      challenger: {
        brierScore: number;
        prAuc: number;
        rocAuc: number;
        rowCount: number;
      };
      comparisonId: string;
      engineVersion: string;
      explanationPassed: boolean;
      incumbent: {
        brierScore: number;
        prAuc: number;
        rocAuc: number;
        rowCount: number;
      };
      latencyPassed: boolean;
      monitoringWindowUsedForSelection: false;
      monitoringWindowUsedForTraining: false;
      outcome: "comparison_passed" | "no_go";
      outcomeReasons: string[];
      primaryMetricPassed: boolean;
      selectedModelName: string;
      trainingDataPolicy: "approved_preparation_replay";
      downstreamAuthority: {
        automaticExecution: false;
        candidateAcceptance: false;
        promotion: false;
        traffic: false;
      };
    };
    decisions: Array<{
      decidedAt: string;
      decidedBy: string;
      decision: RetrainingDecision;
      rationale: string;
    }>;
    disposition: string;
    evaluatedAt: string;
    monitoringReportId: string;
    proposalId: string;
  };
}

export function buildRetrainingReviewWorkspace(
  projectId: string,
  reviews: Review[],
  completedComparisons: CompletedComparison[],
  requestedProposalId?: string,
  candidateAcceptance?: CandidateAcceptance | null,
): RetrainingReviewWorkspace {
  const ordered = [...reviews].sort((left, right) => {
    const leftAt = left.alert_evaluation.retraining_proposal?.created_at ?? "";
    const rightAt = right.alert_evaluation.retraining_proposal?.created_at ?? "";
    return rightAt.localeCompare(leftAt);
  });
  const review =
    ordered.find(
      (item) =>
        item.alert_evaluation.retraining_proposal?.proposal_id === requestedProposalId,
    ) ?? ordered[0] ?? null;
  const proposals = ordered.flatMap((item) => {
    const proposal = item.alert_evaluation.retraining_proposal;
    return proposal == null
      ? []
      : [{
          createdAt: proposal.created_at,
          disposition: item.disposition,
          proposalId: proposal.proposal_id,
        }];
  });
  if (review === null || review.alert_evaluation.retraining_proposal == null) {
    return { projectId, proposals, selected: null };
  }
  const proposal = review.alert_evaluation.retraining_proposal;
  const comparison = review.comparison_requirements;
  const completed = completedComparisons.find(
    (item) => item.proposal_id === proposal.proposal_id,
  ) ?? null;
  return {
    projectId,
    proposals,
    selected: {
      alerts: (review.alert_evaluation.alerts ?? []).map((item) => ({
        metric: item.metric,
        observedValue: item.observed_value,
        severity: item.severity,
        threshold: item.threshold,
      })),
      approval: {
        expiresAt: proposal.approval_request.expires_at,
        requestedAt: proposal.approval_request.requested_at,
        requestedBy: proposal.approval_request.requested_by,
        status: review.approval_evaluation.status,
      },
      authority: {
        automaticExecution: review.automatic_execution,
        candidateAcceptance: review.candidate_acceptance_authorized,
        promotion: review.promotion_authorized,
        traffic: review.traffic_authorized,
        training: review.training_authorized,
      },
      candidateComparisonRequested: review.candidate_comparison_requested,
      candidateAcceptance: candidateAcceptance == null ? null : {
        candidateId: candidateAcceptance.candidate.candidate_id,
        decisions: (candidateAcceptance.decisions ?? []).map((item) => ({
          decidedAt: item.decided_at,
          decidedBy: item.decided_by,
          decision: item.decision,
          rationale: item.rationale,
        })),
        expiresAt: candidateAcceptance.candidate.approval_request.expires_at,
        modelState: candidateAcceptance.model_state,
        modelVersionId: candidateAcceptance.candidate.model_version_id,
        packagingAuthorized: candidateAcceptance.candidate.packaging_authorized,
        promotionAuthorized: candidateAcceptance.candidate.promotion_authorized,
        requestedAt: candidateAcceptance.candidate.approval_request.requested_at,
        requestedBy: candidateAcceptance.candidate.approval_request.requested_by,
        status: candidateAcceptance.evaluation.status,
        trafficAuthorized: candidateAcceptance.candidate.traffic_authorized,
      },
      comparison: {
        comparisonPlanId: comparison.comparison_plan_id,
        comparisonWindowId: comparison.comparison_window_id,
        incumbentModelVersionId: comparison.incumbent_model_version_id,
        maximumInferenceLatencyMs: comparison.maximum_inference_latency_ms,
        minimumLabelCoverage: comparison.minimum_label_coverage,
        minimumLabeledRowCount: comparison.minimum_labeled_row_count,
        primaryMetric: comparison.primary_metric,
        requiredMaterialityThreshold: comparison.required_materiality_threshold,
        requiredMetrics: comparison.required_metrics,
        requiresBaselineImprovement: comparison.requires_baseline_improvement,
        requiresCalibration: comparison.requires_calibration,
        requiresCandidateAcceptance: comparison.requires_candidate_acceptance,
        requiresExplanations: comparison.requires_explanations,
        requiresProductionPromotion: comparison.requires_production_promotion,
        requiresSharedEvaluationWindow: comparison.requires_shared_evaluation_window,
      },
      completedComparison: completed == null ? null : {
        absoluteImprovement: completed.absolute_improvement,
        authorizedAt: completed.authorized_at,
        authorizedBy: completed.authorization.requested_by,
        calibrationPassed: completed.calibration_passed,
        challenger: {
          brierScore: completed.challenger_metrics.brier_score,
          prAuc: completed.challenger_metrics.pr_auc,
          rocAuc: completed.challenger_metrics.roc_auc,
          rowCount: completed.challenger_metrics.row_count,
        },
        comparisonId: completed.comparison_id,
        engineVersion: completed.engine_version,
        explanationPassed: completed.explanation_passed,
        incumbent: {
          brierScore: completed.incumbent_metrics.brier_score,
          prAuc: completed.incumbent_metrics.pr_auc,
          rocAuc: completed.incumbent_metrics.roc_auc,
          rowCount: completed.incumbent_metrics.row_count,
        },
        latencyPassed: completed.latency_passed,
        monitoringWindowUsedForSelection: completed.monitoring_window_used_for_selection,
        monitoringWindowUsedForTraining: completed.monitoring_window_used_for_training,
        outcome: completed.outcome,
        outcomeReasons: completed.outcome_reasons,
        primaryMetricPassed: completed.primary_metric_passed,
        selectedModelName: completed.selected_model_name,
        trainingDataPolicy: completed.training_data_policy,
        downstreamAuthority: {
          automaticExecution: completed.automatic_execution,
          candidateAcceptance: completed.candidate_acceptance_authorized,
          promotion: completed.promotion_authorized,
          traffic: completed.traffic_authorized,
        },
      },
      decisions: (review.decisions ?? []).map((item) => ({
        decidedAt: item.decided_at,
        decidedBy: item.decided_by,
        decision: item.decision,
        rationale: item.rationale,
      })),
      disposition: review.disposition,
      evaluatedAt: review.approval_evaluation.evaluated_at,
      monitoringReportId: proposal.monitoring_report_id,
      proposalId: proposal.proposal_id,
    },
  };
}

export const previewRetrainingReview: RetrainingReviewWorkspace = {
  projectId: "prj_preview-retraining-review",
  proposals: [{
    createdAt: "2026-08-25T18:03:00Z",
    disposition: "pending_review",
    proposalId: "rtp_preview-retraining-proposal",
  }],
  selected: {
    alerts: [
      { metric: "dataset_drift_share", observedValue: 0.75, severity: "warning", threshold: 0.5 },
      { metric: "log_loss_increase", observedValue: 0.14, severity: "warning", threshold: 0.1 },
    ],
    approval: {
      expiresAt: "2026-09-08T18:03:00Z",
      requestedAt: "2026-08-25T18:03:00Z",
      requestedBy: "usr_preview-requester",
      status: "pending",
    },
    authority: {
      automaticExecution: false,
      candidateAcceptance: false,
      promotion: false,
      traffic: false,
      training: false,
    },
    candidateComparisonRequested: false,
    candidateAcceptance: null,
    comparison: {
      comparisonPlanId: "rcp_preview-comparison-plan",
      comparisonWindowId: "mon_preview-performance-window",
      incumbentModelVersionId: "mdl_preview-incumbent",
      maximumInferenceLatencyMs: 100,
      minimumLabelCoverage: 0.82,
      minimumLabeledRowCount: 8200,
      primaryMetric: "roc_auc",
      requiredMaterialityThreshold: 0.02,
      requiredMetrics: ["roc_auc", "pr_auc", "brier_score"],
      requiresBaselineImprovement: true,
      requiresCalibration: true,
      requiresCandidateAcceptance: true,
      requiresExplanations: true,
      requiresProductionPromotion: true,
      requiresSharedEvaluationWindow: true,
    },
    completedComparison: null,
    decisions: [],
    disposition: "pending_review",
    evaluatedAt: "2026-08-25T18:03:00Z",
    monitoringReportId: "mon_preview-performance-window",
    proposalId: "rtp_preview-retraining-proposal",
  },
};
