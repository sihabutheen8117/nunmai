import type { components } from "@nunmai/api-contracts";
import { buildMonitoringWorkspace } from "../../../lib/monitoring";

type BatchJob = components["schemas"]["BatchPredictionJob"];
type LabelBatch = components["schemas"]["DelayedLabelBatchManifest"];
type MonitoringReport = components["schemas"]["MonitoringReportManifest"];
type AlertEvaluation = components["schemas"]["MonitoringAlertEvaluationManifest"];

const ORGANIZATION_PATTERN = /^org_[0-9a-f-]{36}$/;
const ACTOR_PATTERN = /^usr_[0-9a-f-]{36}$/;
const PROJECT_PATTERN = /^prj_[0-9a-f-]{36}$/;
const JOB_PATTERN = /^run_[0-9a-f-]{36}$/;
const LABEL_PATTERN = /^lbl_[0-9a-f-]{36}$/;
const REPORT_PATTERN = /^mon_[0-9a-f-]{36}$/;
const IDEMPOTENCY_PATTERN = /^[A-Za-z0-9._:-]{16,200}$/;

class ProxyError extends Error {
  constructor(readonly status: number, message: string) {
    super(message);
  }
}

function baseUrl() {
  const parsed = new URL(process.env.NUNMAI_API_URL ?? "http://127.0.0.1:8000");
  if (
    !["http:", "https:"].includes(parsed.protocol) ||
    parsed.username ||
    parsed.password ||
    parsed.search ||
    parsed.hash
  ) {
    throw new ProxyError(500, "The control-plane URL is not safely configured.");
  }
  return parsed.toString().replace(/\/$/, "");
}

function contextHeaders(request: Request) {
  const organization = request.headers.get("x-nunmai-tenant-id") ?? "";
  const actor = request.headers.get("x-nunmai-actor-id") ?? "";
  if (!ORGANIZATION_PATTERN.test(organization)) {
    throw new ProxyError(400, "Enter a valid development organization ID.");
  }
  if (!ACTOR_PATTERN.test(actor)) {
    throw new ProxyError(400, "Enter a valid human operator ID.");
  }
  return new Headers({
    Accept: "application/json",
    "X-Correlation-ID": request.headers.get("x-correlation-id") ?? "monitoring-ui",
    "X-Nunmai-Actor-ID": actor,
    "X-Nunmai-Tenant-ID": organization,
  });
}

function message(payload: unknown) {
  if (payload && typeof payload === "object" && "detail" in payload) {
    const detail = payload.detail;
    if (typeof detail === "string") return detail;
    if (
      detail &&
      typeof detail === "object" &&
      "blockers" in detail &&
      Array.isArray(detail.blockers)
    ) {
      return `Monitoring was blocked: ${detail.blockers.join(", ")}.`;
    }
  }
  return "The control plane rejected the monitoring request.";
}

async function json<T>(
  path: string,
  headers: Headers,
  init: RequestInit = {},
): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${baseUrl()}${path}`, {
      ...init,
      cache: "no-store",
      headers,
      signal: AbortSignal.timeout(120_000),
    });
  } catch {
    throw new ProxyError(502, "The Nunmai control plane is unavailable.");
  }
  let payload: unknown = null;
  try {
    payload = await response.json();
  } catch {
    // The controlled fallback below intentionally omits the upstream body.
  }
  if (!response.ok) throw new ProxyError(response.status, message(payload));
  return payload as T;
}

async function workspace(projectId: string, headers: Headers) {
  const project = encodeURIComponent(projectId);
  const [jobs, labels, reports, alertEvaluations] = await Promise.all([
    json<BatchJob[]>(`/v1/projects/${project}/batch-jobs`, headers),
    json<LabelBatch[]>(`/v1/projects/${project}/label-batches`, headers),
    json<MonitoringReport[]>(`/v1/projects/${project}/monitoring-reports`, headers),
    json<AlertEvaluation[]>(`/v1/projects/${project}/monitoring-alert-evaluations`, headers),
  ]);
  return buildMonitoringWorkspace(projectId, jobs, labels, reports, alertEvaluations);
}

function errorResponse(error: unknown) {
  const status = error instanceof ProxyError ? error.status : 500;
  const errorMessage =
    error instanceof Error
      ? error.message
      : "Monitoring evidence could not be loaded.";
  return Response.json(
    { error: errorMessage },
    { status, headers: { "Cache-Control": "no-store" } },
  );
}

export async function GET(request: Request) {
  try {
    const projectId = new URL(request.url).searchParams.get("projectId") ?? "";
    if (!PROJECT_PATTERN.test(projectId)) {
      throw new ProxyError(400, "Enter a valid project ID.");
    }
    return Response.json(await workspace(projectId, contextHeaders(request)), {
      headers: { "Cache-Control": "no-store" },
    });
  } catch (error) {
    return errorResponse(error);
  }
}

export async function POST(request: Request) {
  try {
    const form = await request.formData();
    const action = String(form.get("action") ?? "");
    const projectId = String(form.get("projectId") ?? "");
    const idempotencyKey = String(form.get("idempotencyKey") ?? "");
    if (
      !PROJECT_PATTERN.test(projectId) ||
      !IDEMPOTENCY_PATTERN.test(idempotencyKey)
    ) {
      throw new ProxyError(400, "The project or immutable request key is invalid.");
    }
    const headers = contextHeaders(request);
    headers.set("Idempotency-Key", idempotencyKey);
    if (action === "labels") {
      const jobId = String(form.get("jobId") ?? "");
      const file = form.get("file");
      if (
        !JOB_PATTERN.test(jobId) ||
        !(file instanceof File) ||
        file.size < 1 ||
        file.size > 5_000_000
      ) {
        throw new ProxyError(400, "Choose a valid batch job and label CSV up to 5 MB.");
      }
      headers.set("Content-Type", "text/csv");
      await json<LabelBatch>(
        `/v1/projects/${encodeURIComponent(projectId)}/batch-predictions/${encodeURIComponent(jobId)}/labels`,
        headers,
        { body: await file.arrayBuffer(), method: "POST" },
      );
    } else if (action === "report") {
      const labelBatchId = String(form.get("labelBatchId") ?? "");
      if (!LABEL_PATTERN.test(labelBatchId)) {
        throw new ProxyError(400, "Choose a valid label batch.");
      }
      await json<MonitoringReport>(
        `/v1/projects/${encodeURIComponent(projectId)}/label-batches/${encodeURIComponent(labelBatchId)}/monitoring-reports`,
        headers,
        { method: "POST" },
      );
    } else if (action === "alerts") {
      const monitoringReportId = String(form.get("monitoringReportId") ?? "");
      if (!REPORT_PATTERN.test(monitoringReportId)) {
        throw new ProxyError(400, "Choose a valid monitoring report.");
      }
      await json<AlertEvaluation>(
        `/v1/projects/${encodeURIComponent(projectId)}/monitoring-reports/${encodeURIComponent(monitoringReportId)}/alert-evaluations`,
        headers,
        { method: "POST" },
      );
    } else {
      throw new ProxyError(400, "The monitoring action is invalid.");
    }
    return Response.json(await workspace(projectId, contextHeaders(request)), {
      status: 201,
      headers: { "Cache-Control": "no-store" },
    });
  } catch (error) {
    return errorResponse(error);
  }
}
