import type { components } from "@nunmai/api-contracts";

type ModelPackage = components["schemas"]["ModelPackageManifest"];
type DurableBatchJob = components["schemas"]["BatchPredictionJob"];

export interface BatchPackageOption {
  acceptedAt: string;
  createdAt: string;
  deploymentId: string;
  imageDigest: string;
  modelVersionId: string;
  selectedModelName: string;
  servingInputColumns: string[];
  threshold: number;
}

export interface BatchJobEvidence {
  acceptanceDecisionId: string | null;
  approvalId: string | null;
  attemptCount: number;
  attempts: Array<{
    attemptId: string;
    attemptNumber: number;
    failureCode: string | null;
    orchestratorRunId: string | null;
    state: string;
    transitions: Array<{ occurredAt: string; state: string }>;
  }>;
  batchJobId: string;
  cancellationPermitted: boolean;
  completedAt: string | null;
  deploymentId: string;
  eventTimeColumn: string | null;
  executionDurationMs: number | null;
  inputByteSize: number;
  inputColumns: string[];
  inputSha256: string;
  modelVersionId: string;
  outputByteSize: number | null;
  outputSha256: string | null;
  packageImageDigest: string | null;
  packageManifestSha256: string;
  planId: string | null;
  positivePredictionCount: number | null;
  positivePredictionRate: number | null;
  preparationRunId: string | null;
  progress: number;
  requestedBy: string;
  retryPermitted: boolean;
  rowCount: number;
  runtimeVersion: string | null;
  state: "submitted" | "queued" | "running" | "cancellation_requested" | "succeeded" | "failed" | "cancelled";
  updatedAt: string;
}

export interface BatchScoringWorkspace {
  jobs: BatchJobEvidence[];
  packages: BatchPackageOption[];
  projectId: string;
}

export function buildBatchScoringWorkspace(
  projectId: string,
  packages: ModelPackage[],
  jobs: DurableBatchJob[],
): BatchScoringWorkspace {
  return {
    projectId,
    packages: [...packages]
      .sort((left, right) => right.created_at.localeCompare(left.created_at))
      .map((item) => ({
        acceptedAt: item.accepted_at,
        createdAt: item.created_at,
        deploymentId: item.deployment_id,
        imageDigest: item.image.image_digest,
        modelVersionId: item.model_version_id,
        selectedModelName: item.signature.selected_model_name,
        servingInputColumns: item.serving_input_columns,
        threshold: item.signature.selected_threshold,
      })),
    jobs: [...jobs]
      .sort((left, right) => right.updated_at.localeCompare(left.updated_at))
      .map((item) => {
        const result = item.result ?? null;
        return {
          acceptanceDecisionId: result?.acceptance_decision_id ?? null,
          approvalId: result?.approval_id ?? null,
          attemptCount: item.attempts.length,
          attempts: item.attempts.map((attempt) => ({
            attemptId: attempt.attempt_id,
            attemptNumber: attempt.attempt_number,
            failureCode: attempt.failure_code ?? null,
            orchestratorRunId: attempt.orchestrator_run_id ?? null,
            state: attempt.state,
            transitions: attempt.transitions.map((transition) => ({
              occurredAt: transition.occurred_at,
              state: transition.state,
            })),
          })),
          batchJobId: item.submission.batch_job_id,
          cancellationPermitted: item.cancellation_permitted,
          completedAt: item.completed_at ?? null,
          deploymentId: item.submission.deployment_id,
          eventTimeColumn: item.submission.input_artifact.event_time_column ?? null,
          executionDurationMs: result?.telemetry.execution_duration_ms ?? null,
          inputByteSize: item.submission.input_artifact.byte_size,
          inputColumns: item.submission.input_artifact.columns,
          inputSha256: item.submission.input_artifact.sha256,
          modelVersionId: item.submission.model_version_id,
          outputByteSize: result?.output_artifact.byte_size ?? null,
          outputSha256: result?.output_artifact.sha256 ?? null,
          packageImageDigest: result?.package_image_digest ?? null,
          packageManifestSha256: item.submission.package_manifest_sha256,
          planId: result?.plan_id ?? null,
          positivePredictionCount: result?.telemetry.positive_prediction_count ?? null,
          positivePredictionRate: result?.telemetry.positive_prediction_rate ?? null,
          preparationRunId: result?.preparation_run_id ?? null,
          progress: result?.progress.percent_complete ?? 0,
          requestedBy: item.submission.requested_by,
          retryPermitted: item.retry_permitted,
          rowCount: item.submission.input_artifact.row_count,
          runtimeVersion: result?.runtime_version ?? null,
          state: item.state,
          updatedAt: item.updated_at,
        };
      }),
  };
}

export const previewBatchWorkspace: BatchScoringWorkspace = {
  projectId: "prj_preview-churn-batch",
  packages: [
    {
      acceptedAt: "2026-08-24T14:36:00Z",
      createdAt: "2026-08-24T14:38:00Z",
      deploymentId: "dep_preview-validated-package",
      imageDigest: "sha256:9129a5d8b672…44c1",
      modelVersionId: "mdl_preview-accepted-model",
      selectedModelName: "WeightedEnsemble_L2",
      servingInputColumns: [
        "tenure_months",
        "monthly_charge",
        "support_tickets_90d",
        "contract_type",
      ],
      threshold: 0.42,
    },
  ],
  jobs: [
    {
      acceptanceDecisionId: "apd_preview-acceptance",
      approvalId: "apr_preview-candidate-acceptance",
      attemptCount: 1,
      attempts: [
        {
          attemptId: "tsk_preview-batch-attempt",
          attemptNumber: 1,
          failureCode: null,
          orchestratorRunId: "dagster-preview-run",
          state: "succeeded",
          transitions: [
            { occurredAt: "2026-08-24T15:02:17Z", state: "submitted" },
            { occurredAt: "2026-08-24T15:02:17Z", state: "queued" },
            { occurredAt: "2026-08-24T15:02:17Z", state: "running" },
            { occurredAt: "2026-08-24T15:02:18Z", state: "succeeded" },
          ],
        },
      ],
      batchJobId: "run_preview-batch-20260824",
      cancellationPermitted: false,
      completedAt: "2026-08-24T15:02:18Z",
      deploymentId: "dep_preview-validated-package",
      eventTimeColumn: "prediction_time",
      executionDurationMs: 842,
      inputByteSize: 284912,
      inputColumns: [
        "customer_id",
        "prediction_time",
        "tenure_months",
        "monthly_charge",
        "support_tickets_90d",
        "contract_type",
      ],
      inputSha256: "92e76118c47d…a720",
      modelVersionId: "mdl_preview-accepted-model",
      outputByteSize: 198402,
      outputSha256: "d4c18a4bc09e…f801",
      packageImageDigest: "sha256:9129a5d8b672…44c1",
      packageManifestSha256: "e12b0077cb1f…e118",
      planId: "pln_preview-approved-plan",
      positivePredictionCount: 1842,
      positivePredictionRate: 0.1842,
      preparationRunId: "run_preview-preparation",
      progress: 100,
      requestedBy: "usr_preview-operator",
      retryPermitted: false,
      rowCount: 10000,
      runtimeVersion: "1.4.39",
      state: "succeeded",
      updatedAt: "2026-08-24T15:02:18Z",
    },
  ],
};
