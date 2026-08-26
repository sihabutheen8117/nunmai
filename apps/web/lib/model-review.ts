import type { components } from "@nunmai/api-contracts";

type BaselineManifest = components["schemas"]["BaselineExperimentManifest"];
type CandidateManifest = components["schemas"]["CandidateExperimentManifest"];
type AcceptanceReview = components["schemas"]["CandidateAcceptanceReview"];
type Metrics = components["schemas"]["BinaryClassificationMetrics"];

export type ReviewDecision = "approve" | "reject";
export type ReviewMode = "preview" | "live";

export interface MetricEvidence {
  accuracy: number;
  brierScore: number;
  businessCost: number;
  logLoss: number;
  partition: "train" | "validation" | "test";
  prAuc: number;
  rocAuc: number;
  rowCount: number;
  threshold: number;
}

export interface PartitionComparisonEvidence {
  absoluteImprovement: number;
  baseline: MetricEvidence | null;
  baselineRocAuc: number;
  candidate: MetricEvidence;
  candidateRocAuc: number;
  partition: "validation" | "test";
  passed: boolean;
  requiredImprovement: number;
}

export interface CandidateOption {
  createdAt: string;
  experimentId: string;
  modelState: "registered" | "candidate";
  recommendation: "nominate" | "no_go";
  selectedModelName: string;
  selectedModelType: string;
}

export interface CandidateReviewEvidence {
  approval: {
    expiresAt: string;
    requestedAt: string;
    requestedBy: string;
    requiredRoles: string[];
  } | null;
  baselineExperimentId: string;
  codeImageDigest: string;
  comparisons: PartitionComparisonEvidence[];
  createdAt: string;
  createdBy: string;
  engine: string;
  engineVersion: string;
  experimentId: string;
  featureImportance: Array<{ feature: string; importance: number }>;
  leaderboard: Array<{
    fitTimeSeconds: number;
    modelName: string;
    modelType: string;
    rank: number;
    selected: boolean;
    validationLatencySeconds: number;
    validationScore: number;
  }>;
  lineage: {
    baselineManifestSha256: string;
    modelCardSha256: string;
    modelVersionId: string;
    planId: string;
    planSha256: string;
    preparedManifestSha256: string;
    preparationRunId: string;
    trackingBackend: string;
    trackingRunId: string | null;
  };
  metrics: MetricEvidence[];
  modelCard: {
    byteSize: number;
    mediaType: string;
    recommendationReasons: string[];
    sha256: string;
  };
  modelState: "registered" | "candidate";
  randomSeed: number;
  recommendation: "nominate" | "no_go";
  reproducibility: string;
  resources: {
    budgetAdhered: boolean;
    candidateLimit: number;
    costBudgetAdhered: boolean;
    cpuCount: number;
    estimatedCostUsd: number;
    maxEstimatedCostUsd: number;
    memoryLimitGb: number;
    timeLimitSeconds: number;
    trainedModelCount: number;
    trainingDurationSeconds: number;
    validationLatencyMsPerRow: number;
  };
  selectedModelName: string;
  selectedModelType: string;
  selectedThreshold: number;
  testEvaluatedOnce: boolean;
  testUsedForSelection: boolean;
}

export interface AcceptanceEvidence {
  decisions: Array<{
    decidedAt: string;
    decidedBy: string;
    decision: ReviewDecision;
    rationale: string;
    roles: string[];
  }>;
  evaluatedAt: string;
  modelState: "candidate" | "accepted" | "rejected";
  remainingApprovers: number;
  status: "pending" | "approved" | "rejected" | "expired";
  transitionedAt: string | null;
  transitionedBy: string | null;
  unsatisfiedRoles: string[];
}

export interface ModelReviewWorkspace {
  acceptance: AcceptanceEvidence | null;
  candidates: CandidateOption[];
  projectId: string;
  selected: CandidateReviewEvidence | null;
}

function metricEvidence(metric: Metrics): MetricEvidence {
  return {
    accuracy: metric.accuracy,
    brierScore: metric.brier_score,
    businessCost: metric.business_cost,
    logLoss: metric.log_loss,
    partition: metric.partition,
    prAuc: metric.pr_auc,
    rocAuc: metric.roc_auc,
    rowCount: metric.row_count,
    threshold: metric.threshold,
  };
}

function acceptanceEvidence(review: AcceptanceReview | null): AcceptanceEvidence | null {
  if (review === null) {
    return null;
  }
  return {
    decisions: (review.decisions ?? []).map((decision) => ({
      decidedAt: decision.decided_at,
      decidedBy: decision.decided_by,
      decision: decision.decision,
      rationale: decision.rationale,
      roles: decision.actor_roles,
    })),
    evaluatedAt: review.evaluation.evaluated_at,
    modelState: review.model_state,
    remainingApprovers: review.evaluation.remaining_distinct_approvers,
    status: review.evaluation.status,
    transitionedAt: review.transition?.transitioned_at ?? null,
    transitionedBy: review.transition?.transitioned_by ?? null,
    unsatisfiedRoles: review.evaluation.unsatisfied_roles ?? [],
  };
}

export function buildModelReviewWorkspace(
  projectId: string,
  baselines: BaselineManifest[],
  candidates: CandidateManifest[],
  review: AcceptanceReview | null,
  requestedExperimentId?: string,
): ModelReviewWorkspace {
  const ordered = [...candidates].sort((left, right) =>
    right.created_at.localeCompare(left.created_at),
  );
  const selected =
    ordered.find((candidate) => candidate.experiment_id === requestedExperimentId) ??
    ordered.find((candidate) => candidate.recommendation === "nominate") ??
    ordered[0] ??
    null;

  if (selected === null) {
    return {
      acceptance: null,
      candidates: [],
      projectId,
      selected: null,
    };
  }

  const baseline = baselines.find(
    (item) => item.experiment_id === selected.baseline_experiment_id,
  );
  const baselineMetrics = new Map(
    (baseline?.metrics ?? []).map((metric) => [metric.partition, metricEvidence(metric)]),
  );
  const candidateMetrics = new Map(
    selected.metrics.map((metric) => [metric.partition, metricEvidence(metric)]),
  );
  const comparisons = selected.baseline_comparisons.flatMap((comparison) => {
    const candidateMetric = candidateMetrics.get(comparison.partition);
    if (candidateMetric === undefined) {
      return [];
    }
    return [
      {
        absoluteImprovement: comparison.absolute_improvement,
        baseline: baselineMetrics.get(comparison.partition) ?? null,
        baselineRocAuc: comparison.baseline_value,
        candidate: candidateMetric,
        candidateRocAuc: comparison.candidate_value,
        partition: comparison.partition,
        passed: comparison.passed,
        requiredImprovement: comparison.required_improvement,
      },
    ];
  });

  return {
    acceptance: acceptanceEvidence(review),
    candidates: ordered.map((candidate) => ({
      createdAt: candidate.created_at,
      experimentId: candidate.experiment_id,
      modelState: candidate.model_state,
      recommendation: candidate.recommendation,
      selectedModelName: candidate.selected_model_name,
      selectedModelType: candidate.selected_model_type,
    })),
    projectId,
    selected: {
      approval:
        selected.approval_request === null || selected.approval_request === undefined
          ? null
          : {
              expiresAt: selected.approval_request.expires_at,
              requestedAt: selected.approval_request.requested_at,
              requestedBy: selected.approval_request.requested_by,
              requiredRoles: selected.approval_request.policy.requirements.map(
                (requirement) => requirement.role,
              ),
            },
      baselineExperimentId: selected.baseline_experiment_id,
      codeImageDigest: selected.code_image_digest,
      comparisons,
      createdAt: selected.created_at,
      createdBy: selected.created_by,
      engine: selected.engine,
      engineVersion: selected.engine_version,
      experimentId: selected.experiment_id,
      featureImportance: [...selected.feature_importance]
        .sort((left, right) => Math.abs(right.importance) - Math.abs(left.importance))
        .slice(0, 8),
      leaderboard: [...selected.leaderboard]
        .sort((left, right) => left.rank - right.rank)
        .map((entry) => ({
          fitTimeSeconds: entry.fit_time_seconds,
          modelName: entry.model_name,
          modelType: entry.model_type,
          rank: entry.rank,
          selected: entry.selected,
          validationLatencySeconds: entry.validation_prediction_time_seconds,
          validationScore: entry.validation_score,
        })),
      lineage: {
        baselineManifestSha256: selected.baseline_manifest_sha256,
        modelCardSha256: selected.model_card_artifact.sha256,
        modelVersionId: selected.model_version_id,
        planId: selected.plan_id,
        planSha256: selected.plan_sha256,
        preparedManifestSha256: selected.prepared_manifest_sha256,
        preparationRunId: selected.preparation_run_id,
        trackingBackend: selected.tracking_backend,
        trackingRunId: selected.tracking_run_id ?? null,
      },
      metrics: selected.metrics.map(metricEvidence),
      modelCard: {
        byteSize: selected.model_card_artifact.byte_size,
        mediaType: selected.model_card_artifact.media_type,
        recommendationReasons: selected.recommendation_reasons,
        sha256: selected.model_card_artifact.sha256,
      },
      modelState: selected.model_state,
      randomSeed: selected.random_seed,
      recommendation: selected.recommendation,
      reproducibility: selected.reproducibility,
      resources: {
        budgetAdhered: selected.resource_usage.budget_adhered,
        candidateLimit: selected.resource_budget.candidate_limit,
        costBudgetAdhered: selected.resource_usage.cost_budget_adhered,
        cpuCount: selected.resource_budget.cpu_count,
        estimatedCostUsd: selected.resource_usage.estimated_cost_usd,
        maxEstimatedCostUsd: selected.resource_budget.max_estimated_cost_usd,
        memoryLimitGb: selected.resource_budget.memory_limit_gb,
        timeLimitSeconds: selected.resource_budget.time_limit_seconds,
        trainedModelCount: selected.resource_usage.trained_model_count,
        trainingDurationSeconds: selected.resource_usage.training_duration_seconds,
        validationLatencyMsPerRow:
          selected.resource_usage.validation_inference_latency_ms_per_row,
      },
      selectedModelName: selected.selected_model_name,
      selectedModelType: selected.selected_model_type,
      selectedThreshold: selected.selected_threshold,
      testEvaluatedOnce: selected.test_evaluated_once,
      testUsedForSelection: selected.selection_used_test_data,
    },
  };
}

export const previewModelReview: ModelReviewWorkspace = {
  acceptance: {
    decisions: [],
    evaluatedAt: "2026-08-24T14:32:00Z",
    modelState: "candidate",
    remainingApprovers: 1,
    status: "pending",
    transitionedAt: null,
    transitionedBy: null,
    unsatisfiedRoles: ["ml_reviewer"],
  },
  candidates: [
    {
      createdAt: "2026-08-24T14:28:00Z",
      experimentId: "exp_preview-candidate-evidence",
      modelState: "candidate",
      recommendation: "nominate",
      selectedModelName: "WeightedEnsemble_L2",
      selectedModelType: "WeightedEnsembleModel",
    },
  ],
  projectId: "prj_preview-churn-review",
  selected: {
    approval: {
      expiresAt: "2026-08-31T14:28:00Z",
      requestedAt: "2026-08-24T14:28:00Z",
      requestedBy: "svc_preview-training-worker",
      requiredRoles: ["ml_reviewer"],
    },
    baselineExperimentId: "exp_preview-logistic-baseline",
    codeImageDigest: "sha256:3a7e56a7f24d…8df4",
    comparisons: [
      {
        absoluteImprovement: 0.064,
        baseline: {
          accuracy: 0.746,
          brierScore: 0.181,
          businessCost: 224,
          logLoss: 0.541,
          partition: "validation",
          prAuc: 0.708,
          rocAuc: 0.741,
          rowCount: 1264,
          threshold: 0.39,
        },
        baselineRocAuc: 0.741,
        candidate: {
          accuracy: 0.793,
          brierScore: 0.154,
          businessCost: 183,
          logLoss: 0.476,
          partition: "validation",
          prAuc: 0.781,
          rocAuc: 0.805,
          rowCount: 1264,
          threshold: 0.42,
        },
        candidateRocAuc: 0.805,
        partition: "validation",
        passed: true,
        requiredImprovement: 0.03,
      },
      {
        absoluteImprovement: 0.057,
        baseline: {
          accuracy: 0.738,
          brierScore: 0.187,
          businessCost: 231,
          logLoss: 0.552,
          partition: "test",
          prAuc: 0.699,
          rocAuc: 0.734,
          rowCount: 1264,
          threshold: 0.39,
        },
        baselineRocAuc: 0.734,
        candidate: {
          accuracy: 0.786,
          brierScore: 0.161,
          businessCost: 190,
          logLoss: 0.488,
          partition: "test",
          prAuc: 0.769,
          rocAuc: 0.791,
          rowCount: 1264,
          threshold: 0.42,
        },
        candidateRocAuc: 0.791,
        partition: "test",
        passed: true,
        requiredImprovement: 0.03,
      },
    ],
    createdAt: "2026-08-24T14:28:00Z",
    createdBy: "svc_preview-training-worker",
    engine: "autogluon_tabular",
    engineVersion: "1.6.1",
    experimentId: "exp_preview-candidate-evidence",
    featureImportance: [
      { feature: "feature_0012", importance: 0.284 },
      { feature: "feature_0004", importance: 0.213 },
      { feature: "feature_0009", importance: 0.157 },
      { feature: "feature_0002", importance: 0.106 },
      { feature: "feature_0016", importance: 0.078 },
    ],
    leaderboard: [
      {
        fitTimeSeconds: 18.4,
        modelName: "WeightedEnsemble_L2",
        modelType: "WeightedEnsembleModel",
        rank: 1,
        selected: true,
        validationLatencySeconds: 0.071,
        validationScore: 0.805,
      },
      {
        fitTimeSeconds: 14.7,
        modelName: "LightGBM",
        modelType: "LightGBMModel",
        rank: 2,
        selected: false,
        validationLatencySeconds: 0.052,
        validationScore: 0.797,
      },
    ],
    lineage: {
      baselineManifestSha256: "11e5c27d8c34…748a",
      modelCardSha256: "8767db47f936…72cd",
      modelVersionId: "mdl_preview-candidate-model",
      planId: "pln_preview-approved-plan",
      planSha256: "740fcd91db6a…16d2",
      preparedManifestSha256: "e03fc2ccf258…8631",
      preparationRunId: "run_preview-preparation",
      trackingBackend: "mlflow_rest",
      trackingRunId: "mlflow-preview-run",
    },
    metrics: [],
    modelCard: {
      byteSize: 4862,
      mediaType: "text/markdown",
      recommendationReasons: [
        "Validation ROC AUC improvement exceeds the approved materiality threshold.",
        "Untouched test confirmation, latency, budget, and explanation gates passed.",
      ],
      sha256: "8767db47f936…72cd",
    },
    modelState: "candidate",
    randomSeed: 1729,
    recommendation: "nominate",
    reproducibility: "seeded_best_effort",
    resources: {
      budgetAdhered: true,
      candidateLimit: 4,
      costBudgetAdhered: true,
      cpuCount: 2,
      estimatedCostUsd: 0.006,
      maxEstimatedCostUsd: 1,
      memoryLimitGb: 4,
      timeLimitSeconds: 120,
      trainedModelCount: 2,
      trainingDurationSeconds: 33.1,
      validationLatencyMsPerRow: 0.056,
    },
    selectedModelName: "WeightedEnsemble_L2",
    selectedModelType: "WeightedEnsembleModel",
    selectedThreshold: 0.42,
    testEvaluatedOnce: true,
    testUsedForSelection: false,
  },
};
