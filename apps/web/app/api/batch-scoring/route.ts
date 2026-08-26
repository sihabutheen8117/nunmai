import type { components } from "@nunmai/api-contracts";
import { buildBatchScoringWorkspace } from "../../../lib/batch-scoring";

type ModelPackage = components["schemas"]["ModelPackageManifest"];
type DurableBatchJob = components["schemas"]["BatchPredictionJob"];

const ORGANIZATION_PATTERN = /^org_[0-9a-f-]{36}$/;
const ACTOR_PATTERN = /^usr_[0-9a-f-]{36}$/;
const PROJECT_PATTERN = /^prj_[0-9a-f-]{36}$/;
const DEPLOYMENT_PATTERN = /^dep_[0-9a-f-]{36}$/;
const JOB_PATTERN = /^run_[0-9a-f-]{36}$/;
const IDEMPOTENCY_PATTERN = /^[A-Za-z0-9._:-]{16,200}$/;
const MAX_FILE_BYTES = 10_000_000;

class ProxyError extends Error {
  constructor(readonly status: number, message: string) {
    super(message);
  }
}

function controlPlaneBaseUrl(): string {
  const configured = process.env.NUNMAI_API_URL ?? "http://127.0.0.1:8000";
  const parsed = new URL(configured);
  if (
    !["http:", "https:"].includes(parsed.protocol) ||
    parsed.username !== "" ||
    parsed.password !== "" ||
    parsed.search !== "" ||
    parsed.hash !== ""
  ) {
    throw new ProxyError(500, "The control-plane URL is not safely configured.");
  }
  return parsed.toString().replace(/\/$/, "");
}

function contextHeaders(request: Request): Headers {
  const organizationId = request.headers.get("x-nunmai-tenant-id") ?? "";
  const actorId = request.headers.get("x-nunmai-actor-id") ?? "";
  if (!ORGANIZATION_PATTERN.test(organizationId)) {
    throw new ProxyError(400, "Enter a valid development organization ID.");
  }
  if (!ACTOR_PATTERN.test(actorId)) {
    throw new ProxyError(400, "Enter a valid human operator ID.");
  }
  return new Headers({
    Accept: "application/json",
    "X-Correlation-ID": request.headers.get("x-correlation-id") ?? "batch-scoring-ui",
    "X-Nunmai-Actor-ID": actorId,
    "X-Nunmai-Tenant-ID": organizationId,
  });
}

function errorMessage(payload: unknown): string {
  if (payload !== null && typeof payload === "object" && "detail" in payload) {
    const detail = payload.detail;
    if (typeof detail === "string") return detail;
    if (
      detail !== null &&
      typeof detail === "object" &&
      "blockers" in detail &&
      Array.isArray(detail.blockers)
    ) {
      return `Batch scoring was blocked: ${detail.blockers.join(", ")}.`;
    }
    if (
      detail !== null &&
      typeof detail === "object" &&
      "code" in detail &&
      typeof detail.code === "string"
    ) {
      return `Batch action was rejected: ${detail.code}.`;
    }
  }
  return "The control plane rejected the batch-scoring request.";
}

async function controlPlaneJson<T>(path: string, headers: Headers): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${controlPlaneBaseUrl()}${path}`, {
      cache: "no-store",
      headers,
      signal: AbortSignal.timeout(10_000),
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
  if (!response.ok) throw new ProxyError(response.status, errorMessage(payload));
  return payload as T;
}

async function workspaceFor(projectId: string, headers: Headers) {
  const encodedProject = encodeURIComponent(projectId);
  const [packages, jobs] = await Promise.all([
    controlPlaneJson<ModelPackage[]>(
      `/v1/projects/${encodedProject}/model-packages`,
      headers,
    ),
    controlPlaneJson<DurableBatchJob[]>(
      `/v1/projects/${encodedProject}/batch-jobs`,
      headers,
    ),
  ]);
  return buildBatchScoringWorkspace(projectId, packages, jobs);
}

function errorResponse(error: unknown): Response {
  if (error instanceof ProxyError) {
    return Response.json(
      { error: error.message },
      { headers: { "Cache-Control": "no-store" }, status: error.status },
    );
  }
  return Response.json(
    { error: "Batch-scoring evidence could not be loaded." },
    { headers: { "Cache-Control": "no-store" }, status: 500 },
  );
}

export async function GET(request: Request): Promise<Response> {
  try {
    const url = new URL(request.url);
    const projectId = url.searchParams.get("projectId") ?? "";
    if (!PROJECT_PATTERN.test(projectId)) {
      throw new ProxyError(400, "Enter a valid project ID.");
    }
    const headers = contextHeaders(request);
    const jobId = url.searchParams.get("jobId");
    if (url.searchParams.get("download") === "1") {
      if (jobId === null || !JOB_PATTERN.test(jobId)) {
        throw new ProxyError(400, "The selected batch job ID is invalid.");
      }
      let response: Response;
      try {
        response = await fetch(
          `${controlPlaneBaseUrl()}/v1/projects/${encodeURIComponent(projectId)}` +
            `/batch-predictions/${encodeURIComponent(jobId)}/download`,
          { cache: "no-store", headers, signal: AbortSignal.timeout(30_000) },
        );
      } catch {
        throw new ProxyError(502, "The batch output is unavailable.");
      }
      if (!response.ok) {
        let payload: unknown = null;
        try { payload = await response.json(); } catch { /* controlled below */ }
        throw new ProxyError(response.status, errorMessage(payload));
      }
      return new Response(await response.arrayBuffer(), {
        headers: {
          "Cache-Control": "private, no-store",
          "Content-Disposition": `attachment; filename="${jobId}-predictions.parquet"`,
          "Content-Type": "application/vnd.apache.parquet",
          "X-Content-Type-Options": "nosniff",
        },
      });
    }
    return Response.json(await workspaceFor(projectId, headers), {
      headers: { "Cache-Control": "no-store" },
    });
  } catch (error) {
    return errorResponse(error);
  }
}

export async function POST(request: Request): Promise<Response> {
  try {
    const form = await request.formData();
    const projectId = String(form.get("projectId") ?? "");
    const action = String(form.get("action") ?? "submit");
    if (!PROJECT_PATTERN.test(projectId)) {
      throw new ProxyError(400, "The project ID is invalid.");
    }
    if (["retry", "cancel", "reconcile"].includes(action)) {
      const jobId = String(form.get("jobId") ?? "");
      const rationale = String(form.get("rationale") ?? "").trim();
      if (!JOB_PATTERN.test(jobId)) {
        throw new ProxyError(400, "The selected batch job ID is invalid.");
      }
      if (action !== "reconcile" && (rationale.length < 12 || rationale.length > 500)) {
        throw new ProxyError(400, "Enter a rationale between 12 and 500 characters.");
      }
      const headers = contextHeaders(request);
      headers.set("Content-Type", "application/json");
      let response: Response;
      try {
        response = await fetch(
          `${controlPlaneBaseUrl()}/v1/projects/${encodeURIComponent(projectId)}` +
            `/batch-jobs/${encodeURIComponent(jobId)}/${action}`,
          {
            body: action === "reconcile" ? undefined : JSON.stringify({ rationale }),
            cache: "no-store",
            headers,
            method: "POST",
            signal: AbortSignal.timeout(15_000),
          },
        );
      } catch {
        throw new ProxyError(502, "The durable batch control plane is unavailable.");
      }
      let payload: unknown = null;
      try { payload = await response.json(); } catch { /* controlled below */ }
      if (!response.ok) throw new ProxyError(response.status, errorMessage(payload));
      return Response.json(await workspaceFor(projectId, contextHeaders(request)), {
        headers: { "Cache-Control": "no-store" },
      });
    }
    if (action !== "submit") {
      throw new ProxyError(400, "The batch action is invalid.");
    }
    const deploymentId = String(form.get("deploymentId") ?? "");
    const entityKeyColumn = String(form.get("entityKeyColumn") ?? "").trim();
    const eventTimeColumn = String(form.get("eventTimeColumn") ?? "").trim();
    const idempotencyKey = String(form.get("idempotencyKey") ?? "");
    const file = form.get("file");
    if (!DEPLOYMENT_PATTERN.test(deploymentId)) {
      throw new ProxyError(400, "The project or package ID is invalid.");
    }
    if (
      entityKeyColumn.length < 1 ||
      entityKeyColumn.length > 200 ||
      eventTimeColumn.length > 200
    ) {
      throw new ProxyError(400, "Enter valid entity and optional event-time columns.");
    }
    if (!IDEMPOTENCY_PATTERN.test(idempotencyKey)) {
      throw new ProxyError(400, "The batch retry key is invalid.");
    }
    if (!(file instanceof File) || file.size < 1 || file.size > MAX_FILE_BYTES) {
      throw new ProxyError(400, "Choose a non-empty UTF-8 CSV file up to 10 MB.");
    }
    const headers = contextHeaders(request);
    headers.set("Content-Type", "text/csv");
    headers.set("Idempotency-Key", idempotencyKey);
    const query = new URLSearchParams({ entity_key_column: entityKeyColumn });
    if (eventTimeColumn !== "") query.set("event_time_column", eventTimeColumn);
    let response: Response;
    try {
      response = await fetch(
          `${controlPlaneBaseUrl()}/v1/projects/${encodeURIComponent(projectId)}` +
          `/model-packages/${encodeURIComponent(deploymentId)}/batch-jobs?${query}`,
        {
          body: await file.arrayBuffer(),
          cache: "no-store",
          headers,
          method: "POST",
          signal: AbortSignal.timeout(120_000),
        },
      );
    } catch {
      throw new ProxyError(502, "The Nunmai batch runtime is unavailable.");
    }
    let payload: unknown = null;
    try { payload = await response.json(); } catch { /* controlled below */ }
    if (!response.ok) throw new ProxyError(response.status, errorMessage(payload));
    return Response.json(await workspaceFor(projectId, contextHeaders(request)), {
      headers: { "Cache-Control": "no-store" },
      status: 201,
    });
  } catch (error) {
    return errorResponse(error);
  }
}
