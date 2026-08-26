import type { components } from "@nunmai/api-contracts";
import { buildModelReviewWorkspace } from "../../../lib/model-review";

type BaselineManifest = components["schemas"]["BaselineExperimentManifest"];
type CandidateManifest = components["schemas"]["CandidateExperimentManifest"];
type AcceptanceReview = components["schemas"]["CandidateAcceptanceReview"];
type DecisionRequest = components["schemas"]["CandidateAcceptanceDecisionRequest"];

const ORGANIZATION_PATTERN = /^org_[0-9a-f-]{36}$/;
const ACTOR_PATTERN = /^usr_[0-9a-f-]{36}$/;
const PROJECT_PATTERN = /^prj_[0-9a-f-]{36}$/;
const EXPERIMENT_PATTERN = /^exp_[0-9a-f-]{36}$/;

class ProxyError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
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
    throw new ProxyError(400, "Enter a valid human reviewer ID.");
  }
  return new Headers({
    Accept: "application/json",
    "X-Correlation-ID": request.headers.get("x-correlation-id") ?? "model-review-ui",
    "X-Nunmai-Actor-ID": actorId,
    "X-Nunmai-Tenant-ID": organizationId,
  });
}

async function controlPlaneJson<T>(
  path: string,
  headers: Headers,
  init?: { body: string; method: "POST" },
): Promise<T> {
  const requestHeaders = new Headers(headers);
  if (init !== undefined) {
    requestHeaders.set("Content-Type", "application/json");
  }
  let response: Response;
  try {
    response = await fetch(`${controlPlaneBaseUrl()}${path}`, {
      ...init,
      cache: "no-store",
      headers: requestHeaders,
      signal: AbortSignal.timeout(10_000),
    });
  } catch {
    throw new ProxyError(502, "The Nunmai control plane is unavailable.");
  }

  let payload: unknown;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }
  if (!response.ok) {
    const detail =
      payload !== null &&
      typeof payload === "object" &&
      "detail" in payload &&
      typeof payload.detail === "string"
        ? payload.detail
        : "The control plane rejected the evidence request.";
    throw new ProxyError(response.status, detail);
  }
  return payload as T;
}

async function workspaceFor(
  projectId: string,
  requestedExperimentId: string | undefined,
  headers: Headers,
) {
  const encodedProject = encodeURIComponent(projectId);
  const [baselines, candidates] = await Promise.all([
    controlPlaneJson<BaselineManifest[]>(
      `/v1/projects/${encodedProject}/baseline-experiments`,
      headers,
    ),
    controlPlaneJson<CandidateManifest[]>(
      `/v1/projects/${encodedProject}/candidate-experiments`,
      headers,
    ),
  ]);
  const selected =
    candidates.find((candidate) => candidate.experiment_id === requestedExperimentId) ??
    [...candidates]
      .sort((left, right) => right.created_at.localeCompare(left.created_at))
      .find((candidate) => candidate.recommendation === "nominate") ??
    candidates[0];
  let review: AcceptanceReview | null = null;
  if (selected?.recommendation === "nominate" && selected.approval_request != null) {
    review = await controlPlaneJson<AcceptanceReview>(
      `/v1/projects/${encodedProject}/candidate-experiments/${encodeURIComponent(selected.experiment_id)}/acceptance`,
      headers,
    );
  }
  return buildModelReviewWorkspace(
    projectId,
    baselines,
    candidates,
    review,
    selected?.experiment_id,
  );
}

function errorResponse(error: unknown): Response {
  if (error instanceof ProxyError) {
    return Response.json(
      { error: error.message },
      { headers: { "Cache-Control": "no-store" }, status: error.status },
    );
  }
  return Response.json(
    { error: "Model-review evidence could not be loaded." },
    { headers: { "Cache-Control": "no-store" }, status: 500 },
  );
}

export async function GET(request: Request): Promise<Response> {
  try {
    const url = new URL(request.url);
    const projectId = url.searchParams.get("projectId") ?? "";
    const experimentId = url.searchParams.get("experimentId") ?? undefined;
    if (!PROJECT_PATTERN.test(projectId)) {
      throw new ProxyError(400, "Enter a valid project ID.");
    }
    if (experimentId !== undefined && !EXPERIMENT_PATTERN.test(experimentId)) {
      throw new ProxyError(400, "The selected candidate ID is invalid.");
    }
    return Response.json(
      await workspaceFor(projectId, experimentId, contextHeaders(request)),
      { headers: { "Cache-Control": "no-store" } },
    );
  } catch (error) {
    return errorResponse(error);
  }
}

export async function POST(request: Request): Promise<Response> {
  try {
    let payload: Record<string, unknown>;
    try {
      payload = (await request.json()) as Record<string, unknown>;
    } catch {
      throw new ProxyError(400, "The decision request body must be valid JSON.");
    }
    const projectId = typeof payload.projectId === "string" ? payload.projectId : "";
    const experimentId =
      typeof payload.experimentId === "string" ? payload.experimentId : "";
    const rationale = typeof payload.rationale === "string" ? payload.rationale.trim() : "";
    const decision = payload.decision;
    if (!PROJECT_PATTERN.test(projectId) || !EXPERIMENT_PATTERN.test(experimentId)) {
      throw new ProxyError(400, "The project or candidate ID is invalid.");
    }
    if (
      !(["approve", "reject"] as unknown[]).includes(decision) ||
      rationale.length < 12 ||
      rationale.length > 1000
    ) {
      throw new ProxyError(400, "Choose a decision and provide a substantive rationale.");
    }
    const headers = contextHeaders(request);
    const decisionRequest: DecisionRequest = {
      actor_roles: ["ml_reviewer"],
      decision: decision as "approve" | "reject",
      rationale,
      schema_version: "1.0.0",
    };
    await controlPlaneJson<AcceptanceReview>(
      `/v1/projects/${encodeURIComponent(projectId)}/candidate-experiments/${encodeURIComponent(experimentId)}/acceptance/decisions`,
      headers,
      { body: JSON.stringify(decisionRequest), method: "POST" },
    );
    return Response.json(await workspaceFor(projectId, experimentId, headers), {
      headers: { "Cache-Control": "no-store" },
      status: 201,
    });
  } catch (error) {
    return errorResponse(error);
  }
}
