import type { components } from "@nunmai/api-contracts";
import { buildRetrainingReviewWorkspace } from "../../../lib/retraining-review";

type Review = components["schemas"]["RetrainingProposalReview"];
type DecisionRequest = components["schemas"]["RetrainingProposalDecisionRequest"];
type Comparison = components["schemas"]["RetrainingCandidateComparisonManifest"];
type ExecutionRequest = components["schemas"]["RetrainingExecutionRequest"];
type NominationRequest = components["schemas"]["RetrainedChallengerNominationRequest"];
type AcceptanceReview = components["schemas"]["RetrainedCandidateAcceptanceReview"];
type AcceptanceDecision = components["schemas"]["CandidateAcceptanceDecisionRequest"];

const ORGANIZATION_PATTERN = /^org_[0-9a-f-]{36}$/;
const ACTOR_PATTERN = /^usr_[0-9a-f-]{36}$/;
const PROJECT_PATTERN = /^prj_[0-9a-f-]{36}$/;
const PROPOSAL_PATTERN = /^rtp_[0-9a-f-]{36}$/;
const COMPARISON_PATTERN = /^rtc_[0-9a-f-]{36}$/;

class ProxyError extends Error {
  constructor(readonly status: number, message: string) {
    super(message);
  }
}

function baseUrl() {
  const parsed = new URL(process.env.NUNMAI_API_URL ?? "http://127.0.0.1:8000");
  if (
    !["http:", "https:"].includes(parsed.protocol) ||
    parsed.username || parsed.password || parsed.search || parsed.hash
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
    throw new ProxyError(400, "Enter a valid human reviewer ID.");
  }
  return new Headers({
    Accept: "application/json",
    "X-Correlation-ID": request.headers.get("x-correlation-id") ?? "retraining-review-ui",
    "X-Nunmai-Actor-ID": actor,
    "X-Nunmai-Tenant-ID": organization,
  });
}

async function json<T>(path: string, headers: Headers, init: RequestInit = {}): Promise<T> {
  const requestHeaders = new Headers(headers);
  if (init.body !== undefined) requestHeaders.set("Content-Type", "application/json");
  let response: Response;
  try {
    response = await fetch(`${baseUrl()}${path}`, {
      ...init,
      cache: "no-store",
      headers: requestHeaders,
      signal: AbortSignal.timeout(10_000),
    });
  } catch {
    throw new ProxyError(502, "The Nunmai control plane is unavailable.");
  }
  let payload: unknown = null;
  try { payload = await response.json(); } catch { /* controlled fallback */ }
  if (!response.ok) {
    const rawDetail = payload && typeof payload === "object" && "detail" in payload
      ? payload.detail
      : null;
    const detail = typeof rawDetail === "string"
      ? rawDetail
      : rawDetail && typeof rawDetail === "object" && "blockers" in rawDetail
        && Array.isArray(rawDetail.blockers)
        ? rawDetail.blockers.join(", ")
        : "The control plane rejected the retraining review request.";
    throw new ProxyError(response.status, detail);
  }
  return payload as T;
}

async function workspace(projectId: string, proposalId: string | undefined, headers: Headers) {
  const [reviews, comparisons] = await Promise.all([
    json<Review[]>(
      `/v1/projects/${encodeURIComponent(projectId)}/retraining-proposals`,
      headers,
    ),
    json<Comparison[]>(
      `/v1/projects/${encodeURIComponent(projectId)}/retraining-comparisons`,
      headers,
    ),
  ]);
  const initial = buildRetrainingReviewWorkspace(projectId, reviews, comparisons, proposalId);
  const comparisonId = initial.selected?.completedComparison?.comparisonId;
  let acceptance: AcceptanceReview | null = null;
  if (comparisonId !== undefined) {
    try {
      acceptance = await json<AcceptanceReview>(
        `/v1/projects/${encodeURIComponent(projectId)}/retraining-comparisons/${encodeURIComponent(comparisonId)}/candidate/acceptance`,
        headers,
      );
    } catch (error) {
      if (!(error instanceof ProxyError) || error.status !== 404) throw error;
    }
  }
  return buildRetrainingReviewWorkspace(
    projectId,
    reviews,
    comparisons,
    proposalId,
    acceptance,
  );
}

function errorResponse(error: unknown) {
  const status = error instanceof ProxyError ? error.status : 500;
  const message = error instanceof Error
    ? error.message
    : "Retraining proposal evidence could not be loaded.";
  return Response.json({ error: message }, { status, headers: { "Cache-Control": "no-store" } });
}

export async function GET(request: Request) {
  try {
    const params = new URL(request.url).searchParams;
    const projectId = params.get("projectId") ?? "";
    const proposalId = params.get("proposalId") ?? undefined;
    if (!PROJECT_PATTERN.test(projectId)) throw new ProxyError(400, "Enter a valid project ID.");
    if (proposalId !== undefined && !PROPOSAL_PATTERN.test(proposalId)) {
      throw new ProxyError(400, "The selected retraining proposal ID is invalid.");
    }
    return Response.json(
      await workspace(projectId, proposalId, contextHeaders(request)),
      { headers: { "Cache-Control": "no-store" } },
    );
  } catch (error) { return errorResponse(error); }
}

export async function POST(request: Request) {
  try {
    let payload: Record<string, unknown>;
    try { payload = await request.json() as Record<string, unknown>; }
    catch { throw new ProxyError(400, "The decision request body must be valid JSON."); }
    const projectId = typeof payload.projectId === "string" ? payload.projectId : "";
    const proposalId = typeof payload.proposalId === "string" ? payload.proposalId : "";
    const rationale = typeof payload.rationale === "string" ? payload.rationale.trim() : "";
    const action = payload.action;
    const decision = payload.decision;
    const comparisonId = typeof payload.comparisonId === "string" ? payload.comparisonId : "";
    if (!PROJECT_PATTERN.test(projectId) || !PROPOSAL_PATTERN.test(proposalId)) {
      throw new ProxyError(400, "The project or proposal ID is invalid.");
    }
    const headers = contextHeaders(request);
    if (action === "execute_comparison") {
      if (rationale.length < 12 || rationale.length > 1000) {
        throw new ProxyError(400, "Provide a substantive operations rationale.");
      }
      const body: ExecutionRequest = {
        actor_roles: ["operations_approver"],
        rationale,
        schema_version: "1.0.0",
      };
      headers.set("Idempotency-Key", `retraining-comparison:${proposalId}`);
      await json<Comparison>(
        `/v1/projects/${encodeURIComponent(projectId)}/retraining-proposals/${encodeURIComponent(proposalId)}/comparisons`,
        headers,
        { method: "POST", body: JSON.stringify(body) },
      );
    } else if (action === "nominate_candidate") {
      if (!COMPARISON_PATTERN.test(comparisonId)) {
        throw new ProxyError(400, "The retraining comparison ID is invalid.");
      }
      if (rationale.length < 12 || rationale.length > 1000) {
        throw new ProxyError(400, "Provide a substantive nomination rationale.");
      }
      const body: NominationRequest = {
        actor_roles: ["operations_approver"],
        rationale,
        schema_version: "1.0.0",
      };
      headers.set("Idempotency-Key", `retrained-candidate:${comparisonId}`);
      await json(
        `/v1/projects/${encodeURIComponent(projectId)}/retraining-comparisons/${encodeURIComponent(comparisonId)}/candidate`,
        headers,
        { method: "POST", body: JSON.stringify(body) },
      );
    } else if (action === "candidate_decision") {
      if (!COMPARISON_PATTERN.test(comparisonId)) {
        throw new ProxyError(400, "The retraining comparison ID is invalid.");
      }
      if (!(decision === "approve" || decision === "reject") || rationale.length < 12 || rationale.length > 1000) {
        throw new ProxyError(400, "Choose a candidate decision and provide a substantive rationale.");
      }
      const body: AcceptanceDecision = {
        actor_roles: ["ml_reviewer"],
        decision,
        rationale,
        schema_version: "1.0.0",
      };
      await json<AcceptanceReview>(
        `/v1/projects/${encodeURIComponent(projectId)}/retraining-comparisons/${encodeURIComponent(comparisonId)}/candidate/acceptance/decisions`,
        headers,
        { method: "POST", body: JSON.stringify(body) },
      );
    } else {
      if (!(decision === "approve" || decision === "reject") || rationale.length < 12 || rationale.length > 1000) {
        throw new ProxyError(400, "Choose a decision and provide a substantive rationale.");
      }
      const body: DecisionRequest = {
        actor_roles: ["ml_reviewer"],
        decision,
        rationale,
        schema_version: "1.0.0",
      };
      await json<Review>(
        `/v1/projects/${encodeURIComponent(projectId)}/retraining-proposals/${encodeURIComponent(proposalId)}/decisions`,
        headers,
        { method: "POST", body: JSON.stringify(body) },
      );
    }
    return Response.json(await workspace(projectId, proposalId, headers), {
      status: 201,
      headers: { "Cache-Control": "no-store" },
    });
  } catch (error) { return errorResponse(error); }
}
