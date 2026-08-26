import type { components } from "@nunmai/api-contracts";

type BatchJob = components["schemas"]["BatchPredictionJob"];
type LabelBatch = components["schemas"]["DelayedLabelBatchManifest"];
type MonitoringReport = components["schemas"]["MonitoringReportManifest"];
type AlertEvaluation = components["schemas"]["MonitoringAlertEvaluationManifest"];

export interface MonitoringWorkspace {
  alertEvaluations: Array<{
    alerts: Array<{
      alertId: string;
      metric: string;
      observedValue: number;
      severity: "warning" | "critical";
      threshold: number;
    }>;
    evaluatedAt: string;
    evaluationId: string;
    monitoringReportId: string;
    proposal: null | {
      approvalId: string;
      automaticExecution: false;
      promotionAuthorized: false;
      proposalId: string;
      status: "pending_review";
      trafficAuthorized: false;
      trainingAuthorized: false;
    };
  }>;
  jobs: Array<{
    batchJobId: string;
    completedAt: string;
    deploymentId: string;
    modelVersionId: string;
    positivePredictionRate: number;
    rowCount: number;
  }>;
  labels: Array<{
    batchJobId: string;
    coverage: number;
    cumulativeCoverage: number;
    labelBatchId: string;
    negativeCount: number;
    positiveCount: number;
    receivedAt: string;
    rowCount: number;
    sequenceNumber: number;
  }>;
  projectId: string;
  reports: Array<{
    createdAt: string;
    datasetDriftDetected: boolean;
    driftedFeatureCount: number;
    engineVersion: string;
    labelCoverage: number;
    metrics: Array<{
      currentValue: number;
      delta: number;
      higherIsBetter: boolean;
      metric: string;
      referenceValue: number;
    }>;
    monitoringReportId: string;
    predictionDriftDetected: boolean;
    topFeatures: Array<{ driftDetected: boolean; feature: string; score: number }>;
  }>;
}

export function buildMonitoringWorkspace(
  projectId: string,
  jobs: BatchJob[],
  labels: LabelBatch[],
  reports: MonitoringReport[],
  alertEvaluations: AlertEvaluation[],
): MonitoringWorkspace {
  return {
    alertEvaluations: alertEvaluations.map((item) => ({
      alerts: (item.alerts ?? []).map((alert) => ({
        alertId: alert.alert_id,
        metric: alert.metric,
        observedValue: alert.observed_value,
        severity: alert.severity,
        threshold: alert.threshold,
      })),
      evaluatedAt: item.evaluated_at,
      evaluationId: item.evaluation_id,
      monitoringReportId: item.monitoring_report_id,
      proposal: item.retraining_proposal == null ? null : {
        approvalId: item.retraining_proposal.approval_request.approval_id,
        automaticExecution: item.retraining_proposal.automatic_execution,
        promotionAuthorized: item.retraining_proposal.promotion_authorized,
        proposalId: item.retraining_proposal.proposal_id,
        status: item.retraining_proposal.proposal_status,
        trafficAuthorized: item.retraining_proposal.traffic_authorized,
        trainingAuthorized: item.retraining_proposal.training_authorized,
      },
    })),
    projectId,
    jobs: jobs
      .filter((item) => item.state === "succeeded" && item.result !== null)
      .map((item) => ({
        batchJobId: item.submission.batch_job_id,
        completedAt: item.completed_at ?? item.updated_at,
        deploymentId: item.submission.deployment_id,
        modelVersionId: item.submission.model_version_id,
        positivePredictionRate: item.result?.telemetry.positive_prediction_rate ?? 0,
        rowCount: item.submission.input_artifact.row_count,
      })),
    labels: labels.map((item) => ({
      batchJobId: item.batch_job_id,
      coverage: item.coverage.coverage,
      cumulativeCoverage: item.cumulative_coverage?.coverage ?? item.coverage.coverage,
      labelBatchId: item.label_batch_id,
      negativeCount: item.negative_count,
      positiveCount: item.positive_count,
      receivedAt: item.received_at,
      rowCount: item.row_count,
      sequenceNumber: item.sequence_number,
    })),
    reports: reports.map((item) => ({
      createdAt: item.created_at,
      datasetDriftDetected: item.input_drift.dataset_drift_detected,
      driftedFeatureCount: item.input_drift.drifted_feature_count,
      engineVersion: item.engine_version,
      labelCoverage: item.label_coverage,
      metrics: item.performance.metrics.map((metric) => ({
        currentValue: metric.current_value,
        delta: metric.delta,
        higherIsBetter: metric.higher_is_better,
        metric: metric.metric,
        referenceValue: metric.reference_value,
      })),
      monitoringReportId: item.monitoring_report_id,
      predictionDriftDetected: item.prediction_drift.drift_detected,
      topFeatures: (item.input_drift.top_features ?? []).map((feature) => ({
        driftDetected: feature.drift_detected,
        feature: feature.feature,
        score: feature.score,
      })),
    })),
  };
}

export const previewMonitoringWorkspace: MonitoringWorkspace = {
  alertEvaluations: [{
    alerts: [{
      alertId: "alt_preview-log-loss-alert",
      metric: "log_loss_increase",
      observedValue: 0.12,
      severity: "warning",
      threshold: 0.1,
    }],
    evaluatedAt: "2026-08-25T18:03:00Z",
    evaluationId: "ale_preview-policy-evaluation",
    monitoringReportId: "mon_preview-performance-window",
    proposal: {
      approvalId: "apr_preview-retraining-review",
      automaticExecution: false,
      promotionAuthorized: false,
      proposalId: "rtp_preview-retraining-proposal",
      status: "pending_review",
      trafficAuthorized: false,
      trainingAuthorized: false,
    },
  }],
  projectId: "prj_preview-monitoring",
  jobs: [{
    batchJobId: "run_preview-scoring-window",
    completedAt: "2026-08-25T10:10:00Z",
    deploymentId: "dep_preview-validated-package",
    modelVersionId: "mdl_preview-accepted-model",
    positivePredictionRate: 0.184,
    rowCount: 10000,
  }],
  labels: [{
    batchJobId: "run_preview-scoring-window",
    coverage: 0.82,
    cumulativeCoverage: 0.82,
    labelBatchId: "lbl_preview-delayed-outcomes",
    negativeCount: 6732,
    positiveCount: 1468,
    receivedAt: "2026-08-25T18:00:00Z",
    rowCount: 8200,
    sequenceNumber: 1,
  }],
  reports: [{
    createdAt: "2026-08-25T18:02:00Z",
    datasetDriftDetected: false,
    driftedFeatureCount: 1,
    engineVersion: "0.7.21",
    labelCoverage: 0.82,
    metrics: [
      { currentValue: 0.84, delta: -0.03, higherIsBetter: true, metric: "roc_auc", referenceValue: 0.87 },
      { currentValue: 0.61, delta: -0.04, higherIsBetter: true, metric: "pr_auc", referenceValue: 0.65 },
      { currentValue: 0.14, delta: 0.02, higherIsBetter: false, metric: "brier_score", referenceValue: 0.12 },
      { currentValue: 0.51, delta: 0.12, higherIsBetter: false, metric: "log_loss", referenceValue: 0.39 },
      { currentValue: 0.81, delta: -0.02, higherIsBetter: true, metric: "accuracy", referenceValue: 0.83 },
    ],
    monitoringReportId: "mon_preview-performance-window",
    predictionDriftDetected: false,
    topFeatures: [
      { driftDetected: true, feature: "support_tickets_90d", score: 0.24 },
      { driftDetected: false, feature: "monthly_charge", score: 0.11 },
    ],
  }],
};
