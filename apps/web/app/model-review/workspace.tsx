"use client";

import { FormEvent, useMemo, useState } from "react";
import {
  type ModelReviewWorkspace as WorkspaceData,
  type ReviewDecision,
  previewModelReview,
} from "../../lib/model-review";

const lifecycle = [
  { label: "Data connected", state: "complete" },
  { label: "Plan approved", state: "complete" },
  { label: "Dataset prepared", state: "complete" },
  { label: "Models compared", state: "complete" },
  { label: "Candidate review", state: "current" },
  { label: "Package & deploy", state: "locked" },
] as const;

function compact(value: string): string {
  return value.length <= 25 ? value : `${value.slice(0, 14)}…${value.slice(-7)}`;
}

function dateTime(value: string): string {
  const parsed = new Date(value);
  return Number.isNaN(parsed.valueOf())
    ? value
    : new Intl.DateTimeFormat("en", {
        dateStyle: "medium",
        timeStyle: "short",
      }).format(parsed);
}

function percent(value: number): string {
  return `${(value * 100).toFixed(1)}%`;
}

function metric(value: number): string {
  return value.toFixed(3);
}

function dollars(value: number): string {
  return new Intl.NumberFormat("en-US", {
    currency: "USD",
    maximumFractionDigits: value < 0.1 ? 3 : 2,
    style: "currency",
  }).format(value);
}

function errorMessage(payload: unknown): string {
  return payload !== null &&
    typeof payload === "object" &&
    "error" in payload &&
    typeof payload.error === "string"
    ? payload.error
    : "The evidence request failed.";
}

export default function ModelReviewWorkspace() {
  const [workspace, setWorkspace] = useState<WorkspaceData>(previewModelReview);
  const [mode, setMode] = useState<"preview" | "live">("preview");
  const [organizationId, setOrganizationId] = useState("");
  const [projectId, setProjectId] = useState("");
  const [actorId, setActorId] = useState("");
  const [rationale, setRationale] = useState("");
  const [pendingAction, setPendingAction] = useState<"load" | ReviewDecision | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const selected = workspace.selected;
  const acceptance = workspace.acceptance;

  const requestHeaders = useMemo(
    () => ({
      "X-Correlation-ID": `model-review-ui-${Date.now()}`,
      "X-Nunmai-Actor-ID": actorId.trim(),
      "X-Nunmai-Tenant-ID": organizationId.trim(),
    }),
    [actorId, organizationId],
  );

  async function loadLiveEvidence(experimentId?: string): Promise<void> {
    setPendingAction("load");
    setNotice(null);
    try {
      const query = new URLSearchParams({ projectId: projectId.trim() });
      if (experimentId !== undefined) {
        query.set("experimentId", experimentId);
      }
      const response = await fetch(`/api/model-review?${query.toString()}`, {
        cache: "no-store",
        headers: requestHeaders,
      });
      const payload: unknown = await response.json();
      if (!response.ok) {
        throw new Error(errorMessage(payload));
      }
      setWorkspace(payload as WorkspaceData);
      setMode("live");
      setRationale("");
      setNotice("Live immutable evidence loaded from the Nunmai control plane.");
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "The evidence request failed.");
    } finally {
      setPendingAction(null);
    }
  }

  async function connect(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    await loadLiveEvidence();
  }

  async function decide(decision: ReviewDecision): Promise<void> {
    if (selected === null || mode !== "live") {
      return;
    }
    setPendingAction(decision);
    setNotice(null);
    try {
      const response = await fetch("/api/model-review", {
        body: JSON.stringify({
          decision,
          experimentId: selected.experimentId,
          projectId: workspace.projectId,
          rationale: rationale.trim(),
        }),
        headers: { ...requestHeaders, "Content-Type": "application/json" },
        method: "POST",
      });
      const payload: unknown = await response.json();
      if (!response.ok) {
        throw new Error(errorMessage(payload));
      }
      setWorkspace(payload as WorkspaceData);
      setRationale("");
      setNotice(
        decision === "approve"
          ? "Approval was recorded as immutable evidence."
          : "Rejection was recorded as immutable evidence.",
      );
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "The decision could not be recorded.");
    } finally {
      setPendingAction(null);
    }
  }

  const validation = selected?.comparisons.find(
    (comparison) => comparison.partition === "validation",
  );
  const test = selected?.comparisons.find((comparison) => comparison.partition === "test");
  const maxImportance = Math.max(
    0.000001,
    ...(selected?.featureImportance.map((item) => Math.abs(item.importance)) ?? []),
  );
  const passedComparisonCount = selected?.comparisons.filter(
    (comparison) => comparison.passed,
  ).length ?? 0;
  const terminal = acceptance?.modelState === "accepted" || acceptance?.modelState === "rejected";
  const canDecide =
    mode === "live" &&
    selected?.recommendation === "nominate" &&
    acceptance?.status === "pending" &&
    !terminal &&
    rationale.trim().length >= 12 &&
    pendingAction === null;

  return (
    <main className="reviewApp">
      <aside className="reviewRail">
        <a className="reviewBrand" href="/" aria-label="Nunmai home">
          <span className="brandMark" aria-hidden="true">N</span>
          <span>Nunmai</span>
        </a>
        <div className="railProject">
          <span className="railLabel">Workspace</span>
          <strong>Model evidence</strong>
          <span>{mode === "live" ? compact(workspace.projectId) : "Illustrative preview"}</span>
        </div>
        <ol className="reviewLifecycle" aria-label="Prediction lifecycle">
          {lifecycle.map((item, index) => (
            <li className={`lifecycleItem ${item.state}`} key={item.label}>
              <span className="lifecycleIndex">{String(index + 1).padStart(2, "0")}</span>
              <span>{item.label}</span>
            </li>
          ))}
        </ol>
        <div className="railGuard">
          <span className="guardIcon" aria-hidden="true">✓</span>
          <div>
            <strong>Governed review</strong>
            <p>Decisions are append-only and bind exact evidence.</p>
          </div>
        </div>
      </aside>

      <section className="reviewSurface">
        <header className="reviewTopbar">
          <div>
            <span className="breadcrumb">Projects / Build / Candidate review</span>
            <h1>Choose with evidence, not instinct.</h1>
          </div>
          <div className={`modeBadge ${mode}`}>
            <span aria-hidden="true" />
            {mode === "live" ? "Live evidence" : "Preview evidence"}
          </div>
        </header>

        <section className="connectionPanel" aria-labelledby="connection-heading">
          <div className="connectionIntro">
            <span className="panelKicker">Development connection</span>
            <h2 id="connection-heading">Open a retained project review</h2>
            <p>
              Local IDs are held in this page only. Production identity will come from a
              validated token and policy—not these fields.
            </p>
          </div>
          <form className="connectionForm" onSubmit={connect}>
            <label>
              Organization ID
              <input
                autoComplete="off"
                onChange={(event) => setOrganizationId(event.target.value)}
                placeholder="org_00000000-…"
                required
                value={organizationId}
              />
            </label>
            <label>
              Project ID
              <input
                autoComplete="off"
                onChange={(event) => setProjectId(event.target.value)}
                placeholder="prj_00000000-…"
                required
                value={projectId}
              />
            </label>
            <label>
              Reviewer ID
              <input
                autoComplete="off"
                onChange={(event) => setActorId(event.target.value)}
                placeholder="usr_00000000-…"
                required
                value={actorId}
              />
            </label>
            <button className="loadEvidence" disabled={pendingAction !== null} type="submit">
              {pendingAction === "load" ? "Loading…" : "Load live evidence"}
            </button>
          </form>
          <button
            className="previewReset"
            onClick={() => {
              setWorkspace(previewModelReview);
              setMode("preview");
              setNotice("Returned to non-persistent illustrative evidence.");
              setRationale("");
            }}
            type="button"
          >
            View preview
          </button>
        </section>

        {notice !== null && (
          <div className="reviewNotice" role="status" aria-live="polite">
            {notice}
          </div>
        )}

        {selected === null ? (
          <section className="emptyReview">
            <span>0 candidates</span>
            <h2>No retained candidate evidence yet.</h2>
            <p>Complete baseline and governed candidate training, then reload this project.</p>
          </section>
        ) : (
          <>
            <section className="candidateHeading">
              <div>
                <span className="panelKicker">Recommended candidate</span>
                <div className="candidateTitleLine">
                  <h2>{selected.selectedModelName}</h2>
                  <span className={`recommendation ${selected.recommendation}`}>
                    {selected.recommendation === "nominate" ? "Nominated" : "No-go"}
                  </span>
                </div>
                <p>
                  {selected.engine} {selected.engineVersion} · {selected.selectedModelType} ·
                  seed {selected.randomSeed}
                </p>
              </div>
              <label className="candidateSelect">
                Candidate run
                <select
                  disabled={pendingAction !== null || workspace.candidates.length < 2}
                  onChange={(event) => {
                    if (mode === "live") {
                      void loadLiveEvidence(event.target.value);
                    }
                  }}
                  value={selected.experimentId}
                >
                  {workspace.candidates.map((candidate) => (
                    <option key={candidate.experimentId} value={candidate.experimentId}>
                      {candidate.selectedModelName} · {candidate.recommendation}
                    </option>
                  ))}
                </select>
              </label>
            </section>

            <section className="evidenceKpis" aria-label="Candidate summary">
              <article>
                <span>Validation ROC AUC</span>
                <strong>{validation === undefined ? "—" : metric(validation.candidateRocAuc)}</strong>
                <small>
                  {validation === undefined
                    ? "No validation comparison"
                    : `+${percent(validation.absoluteImprovement)} vs baseline`}
                </small>
              </article>
              <article>
                <span>Untouched test ROC AUC</span>
                <strong>{test === undefined ? "—" : metric(test.candidateRocAuc)}</strong>
                <small>{selected.testEvaluatedOnce ? "Evaluated exactly once" : "Gate missing"}</small>
              </article>
              <article>
                <span>Validation latency</span>
                <strong>{selected.resources.validationLatencyMsPerRow.toFixed(2)} ms</strong>
                <small>per row · selected model</small>
              </article>
              <article>
                <span>Estimated training cost</span>
                <strong>{dollars(selected.resources.estimatedCostUsd)}</strong>
                <small>cap {dollars(selected.resources.maxEstimatedCostUsd)}</small>
              </article>
            </section>

            <div className="reviewGrid">
              <div className="reviewColumn">
                <section className="reviewCard comparisonCard">
                  <div className="cardHeading">
                    <div>
                      <span className="panelKicker">Baseline comparison</span>
                      <h3>Material improvement held on test.</h3>
                    </div>
                    <span
                      className={`gatePill ${passedComparisonCount === selected.comparisons.length ? "pass" : "fail"}`}
                    >
                      {passedComparisonCount} / {selected.comparisons.length} gates passed
                    </span>
                  </div>
                  <div className="comparisonTableWrap">
                    <table className="comparisonTable">
                      <thead>
                        <tr>
                          <th>Context</th>
                          <th>Logistic baseline</th>
                          <th>Candidate</th>
                          <th>Required</th>
                          <th>Gate</th>
                        </tr>
                      </thead>
                      <tbody>
                        {selected.comparisons.map((comparison) => (
                          <tr key={comparison.partition}>
                            <th>{comparison.partition}</th>
                            <td>{metric(comparison.baselineRocAuc)}</td>
                            <td>
                              <strong>{metric(comparison.candidateRocAuc)}</strong>
                              <small>+{percent(comparison.absoluteImprovement)}</small>
                            </td>
                            <td>+{percent(comparison.requiredImprovement)}</td>
                            <td>
                              <span className={`tableGate ${comparison.passed ? "pass" : "fail"}`}>
                                {comparison.passed ? "Pass" : "Fail"}
                              </span>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </section>

                <section className="reviewCard modelCardEvidence">
                  <div className="cardHeading">
                    <div>
                      <span className="panelKicker">Retained model card</span>
                      <h3>Why this model may advance</h3>
                    </div>
                    <span className="evidenceHash" title={selected.modelCard.sha256}>
                      {compact(selected.modelCard.sha256)}
                    </span>
                  </div>
                  <ul className="reasonList">
                    {selected.modelCard.recommendationReasons.map((reason) => (
                      <li key={reason}>{reason}</li>
                    ))}
                  </ul>
                  <div className="modelFacts">
                    <div><span>Intended stage</span><strong>Packaging validation</strong></div>
                    <div><span>Reproducibility</span><strong>{selected.reproducibility.replaceAll("_", " ")}</strong></div>
                    <div><span>Threshold</span><strong>{selected.selectedThreshold.toFixed(3)}</strong></div>
                    <div><span>Artifact</span><strong>{selected.modelCard.mediaType} · {selected.modelCard.byteSize.toLocaleString()} B</strong></div>
                  </div>
                  <div className="guardrailNote">
                    <strong>Boundary:</strong> acceptance permits packaging checks. It does not
                    deploy, promote a champion, or authorize production traffic.
                  </div>
                </section>

                <section className="reviewCard">
                  <div className="cardHeading">
                    <div>
                      <span className="panelKicker">Candidate leaderboard</span>
                      <h3>Selection context</h3>
                    </div>
                    <span className="subtleCount">{selected.resources.trainedModelCount} trained</span>
                  </div>
                  <div className="comparisonTableWrap">
                    <table className="comparisonTable compactTable">
                      <thead>
                        <tr><th>Rank</th><th>Model</th><th>Validation</th><th>Fit</th></tr>
                      </thead>
                      <tbody>
                        {selected.leaderboard.map((entry) => (
                          <tr key={entry.modelName}>
                            <td>#{entry.rank}</td>
                            <th>{entry.modelName}{entry.selected && <span className="selectedTag">Selected</span>}</th>
                            <td>{metric(entry.validationScore)}</td>
                            <td>{entry.fitTimeSeconds.toFixed(1)} s</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </section>
              </div>

              <div className="reviewColumn">
                <section className="reviewCard decisionCard">
                  <div className="cardHeading">
                    <div>
                      <span className="panelKicker">Independent acceptance</span>
                      <h3>Reviewer decision</h3>
                    </div>
                    <span className={`approvalStatus ${acceptance?.status ?? "unavailable"}`}>
                      {acceptance?.status ?? "Unavailable"}
                    </span>
                  </div>

                  <div className="approvalContext">
                    <div>
                      <span>Current state</span>
                      <strong>{acceptance?.modelState ?? selected.modelState}</strong>
                    </div>
                    <div>
                      <span>Required role</span>
                      <strong>
                        {selected.approval?.requiredRoles
                          .map((role) => role.replaceAll("_", " "))
                          .join(", ") ?? "Not nominated"}
                      </strong>
                    </div>
                    <div>
                      <span>Expires</span>
                      <strong>{selected.approval === null ? "—" : dateTime(selected.approval.expiresAt)}</strong>
                    </div>
                  </div>

                  {acceptance?.decisions.map((decision) => (
                    <div className="priorDecision" key={`${decision.decidedBy}-${decision.decidedAt}`}>
                      <span>{decision.decision}</span>
                      <strong>{compact(decision.decidedBy)}</strong>
                      <p>{decision.rationale}</p>
                    </div>
                  ))}

                  <label className="rationaleField">
                    Decision rationale
                    <textarea
                      disabled={mode !== "live" || terminal}
                      maxLength={1000}
                      onChange={(event) => setRationale(event.target.value)}
                      placeholder={
                        mode === "live"
                          ? "Explain why the evidence supports approval or rejection…"
                          : "Connect live evidence to record an immutable decision."
                      }
                      rows={5}
                      value={rationale}
                    />
                    <span>{rationale.trim().length} / 1000 · minimum 12 characters</span>
                  </label>
                  <div className="decisionActions">
                    <button
                      className="rejectAction"
                      disabled={!canDecide}
                      onClick={() => void decide("reject")}
                      type="button"
                    >
                      {pendingAction === "reject" ? "Recording…" : "Reject candidate"}
                    </button>
                    <button
                      className="approveAction"
                      disabled={!canDecide}
                      onClick={() => void decide("approve")}
                      type="button"
                    >
                      {pendingAction === "approve" ? "Recording…" : "Approve candidate"}
                    </button>
                  </div>
                  <p className="decisionFootnote">
                    {mode === "preview"
                      ? "Preview actions are intentionally disabled."
                      : terminal
                        ? `This model reached the terminal ${acceptance?.modelState} state.`
                        : `${acceptance?.remainingApprovers ?? 0} qualifying reviewer decision required.`}
                  </p>
                </section>

                <section className="reviewCard importanceCard">
                  <div className="cardHeading">
                    <div>
                      <span className="panelKicker">Global explanation</span>
                      <h3>Feature importance</h3>
                    </div>
                    <span className="gatePill pass">Available</span>
                  </div>
                  <div className="importanceList">
                    {selected.featureImportance.map((item) => (
                      <div className="importanceRow" key={item.feature}>
                        <span>{item.feature}</span>
                        <div><i style={{ width: `${Math.max(4, Math.abs(item.importance) / maxImportance * 100)}%` }} /></div>
                        <strong>{item.importance.toFixed(3)}</strong>
                      </div>
                    ))}
                  </div>
                  <p className="cardFootnote">
                    Aggregate AutoGluon importance only. Source category values and row-level
                    explanations are not exposed here.
                  </p>
                </section>

                <section className="reviewCard budgetCard">
                  <div className="cardHeading">
                    <div>
                      <span className="panelKicker">Resource envelope</span>
                      <h3>Budget adherence</h3>
                    </div>
                    <span className={`gatePill ${selected.resources.budgetAdhered ? "pass" : "fail"}`}>
                      {selected.resources.budgetAdhered ? "Within budget" : "Exceeded"}
                    </span>
                  </div>
                  <div className="budgetGrid">
                    <div><span>Duration</span><strong>{selected.resources.trainingDurationSeconds.toFixed(1)} / {selected.resources.timeLimitSeconds}s</strong></div>
                    <div><span>Models</span><strong>{selected.resources.trainedModelCount} / {selected.resources.candidateLimit}</strong></div>
                    <div><span>CPU</span><strong>{selected.resources.cpuCount} cores</strong></div>
                    <div><span>Memory</span><strong>{selected.resources.memoryLimitGb} GB soft limit</strong></div>
                  </div>
                </section>
              </div>
            </div>

            <details className="lineagePanel">
              <summary>Inspect immutable lineage</summary>
              <div className="lineageGrid">
                <div><span>Candidate experiment</span><code>{selected.experimentId}</code></div>
                <div><span>Model version</span><code>{selected.lineage.modelVersionId}</code></div>
                <div><span>Approved plan</span><code>{selected.lineage.planId}</code></div>
                <div><span>Preparation run</span><code>{selected.lineage.preparationRunId}</code></div>
                <div><span>Plan SHA-256</span><code>{selected.lineage.planSha256}</code></div>
                <div><span>Prepared SHA-256</span><code>{selected.lineage.preparedManifestSha256}</code></div>
                <div><span>Baseline SHA-256</span><code>{selected.lineage.baselineManifestSha256}</code></div>
                <div><span>Tracking</span><code>{selected.lineage.trackingBackend} / {selected.lineage.trackingRunId ?? "local"}</code></div>
              </div>
            </details>
          </>
        )}
      </section>
    </main>
  );
}
