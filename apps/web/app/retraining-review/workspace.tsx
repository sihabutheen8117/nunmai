"use client";

import { FormEvent, useMemo, useState } from "react";
import {
  type RetrainingDecision,
  type RetrainingReviewWorkspace as Workspace,
  previewRetrainingReview,
} from "../../lib/retraining-review";

function compact(value: string) {
  return value.length <= 24 ? value : `${value.slice(0, 14)}...${value.slice(-6)}`;
}

function percent(value: number) {
  return `${(value * 100).toFixed(1)}%`;
}

function metric(value: number) {
  return value.toFixed(3);
}

function errorMessage(payload: unknown) {
  return payload && typeof payload === "object" && "error" in payload
    && typeof payload.error === "string"
    ? payload.error
    : "The retraining review request failed.";
}

export default function RetrainingReviewWorkspace() {
  const [workspace, setWorkspace] = useState<Workspace>(previewRetrainingReview);
  const [live, setLive] = useState(false);
  const [organizationId, setOrganizationId] = useState("");
  const [projectId, setProjectId] = useState("");
  const [actorId, setActorId] = useState("");
  const [rationale, setRationale] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const selected = workspace.selected;
  const requestHeaders = useMemo(() => ({
    "X-Correlation-ID": `retraining-review-ui-${crypto.randomUUID()}`,
    "X-Nunmai-Actor-ID": actorId.trim(),
    "X-Nunmai-Tenant-ID": organizationId.trim(),
  }), [actorId, organizationId]);

  async function load(proposalId?: string) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const query = new URLSearchParams({ projectId: projectId.trim() });
      if (proposalId !== undefined) query.set("proposalId", proposalId);
      const response = await fetch(`/api/retraining-review?${query}`, {
        cache: "no-store",
        headers: requestHeaders,
      });
      const payload: unknown = await response.json();
      if (!response.ok) throw new Error(errorMessage(payload));
      setWorkspace(payload as Workspace);
      setLive(true);
      setRationale("");
      setNotice("Live immutable proposal and comparison requirements loaded.");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Evidence could not be loaded.");
    } finally {
      setBusy(false);
    }
  }

  async function connect(event: FormEvent) {
    event.preventDefault();
    await load();
  }

  async function decide(decision: RetrainingDecision) {
    if (!live || selected === null) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const response = await fetch("/api/retraining-review", {
        method: "POST",
        headers: { ...requestHeaders, "Content-Type": "application/json" },
        body: JSON.stringify({
          decision,
          projectId: workspace.projectId,
          proposalId: selected.proposalId,
          rationale: rationale.trim(),
        }),
      });
      const payload: unknown = await response.json();
      if (!response.ok) throw new Error(errorMessage(payload));
      setWorkspace(payload as Workspace);
      setRationale("");
      setNotice(
        decision === "approve"
          ? "Comparison request approved. Training and lifecycle authorities remain false."
          : "Proposal rejection was recorded as immutable evidence.",
      );
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Decision could not be recorded.");
    } finally {
      setBusy(false);
    }
  }

  async function executeComparison() {
    if (!live || selected === null) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const response = await fetch("/api/retraining-review", {
        method: "POST",
        headers: { ...requestHeaders, "Content-Type": "application/json" },
        body: JSON.stringify({
          action: "execute_comparison",
          projectId: workspace.projectId,
          proposalId: selected.proposalId,
          rationale: rationale.trim(),
        }),
      });
      const payload: unknown = await response.json();
      if (!response.ok) throw new Error(errorMessage(payload));
      setWorkspace(payload as Workspace);
      setRationale("");
      setNotice(
        "The bounded training and shared-window comparison completed. Candidate acceptance, promotion, and traffic authority remain false.",
      );
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Comparison could not be executed.");
    } finally {
      setBusy(false);
    }
  }

  async function submitCandidateAction(
    action: "nominate_candidate" | "candidate_decision",
    decision?: RetrainingDecision,
  ) {
    const comparisonId = selected?.completedComparison?.comparisonId;
    if (!live || selected === null || comparisonId === undefined) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const response = await fetch("/api/retraining-review", {
        method: "POST",
        headers: { ...requestHeaders, "Content-Type": "application/json" },
        body: JSON.stringify({
          action,
          comparisonId,
          decision,
          projectId: workspace.projectId,
          proposalId: selected.proposalId,
          rationale: rationale.trim(),
        }),
      });
      const payload: unknown = await response.json();
      if (!response.ok) throw new Error(errorMessage(payload));
      setWorkspace(payload as Workspace);
      setRationale("");
      setNotice(
        action === "nominate_candidate"
          ? "The passing challenger is now a candidate awaiting an independent ML review."
          : decision === "approve"
            ? "Candidate acceptance was recorded. Packaging, promotion, and traffic authority remain false."
            : "Candidate rejection was recorded as a terminal immutable transition.",
      );
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Candidate review could not be recorded.");
    } finally {
      setBusy(false);
    }
  }

  const selfReview = selected?.approval.requestedBy === actorId.trim();
  const canDecide = live && selected?.approval.status === "pending" && !selfReview
    && rationale.trim().length >= 12 && !busy;
  const priorReviewer = selected?.decisions.some(
    (item) => item.decidedBy === actorId.trim(),
  ) ?? false;
  const canExecute = live && selected?.approval.status === "approved"
    && selected.candidateComparisonRequested && selected.completedComparison === null
    && !selfReview && !priorReviewer && rationale.trim().length >= 12 && !busy;
  const candidateAcceptance = selected?.candidateAcceptance ?? null;
  const canNominate = live
    && selected?.completedComparison?.outcome === "comparison_passed"
    && candidateAcceptance === null
    && selected.completedComparison.authorizedBy === actorId.trim()
    && rationale.trim().length >= 12 && !busy;
  const canDecideCandidate = live && candidateAcceptance?.status === "pending"
    && candidateAcceptance.requestedBy !== actorId.trim()
    && rationale.trim().length >= 12 && !busy;

  return (
    <main className="reviewApp batchApp">
      <aside className="reviewRail">
        <a className="reviewBrand" href="/" aria-label="Nunmai home"><span className="brandMark">N</span><span>Nunmai</span></a>
        <div className="railProject"><span className="railLabel">Workspace</span><strong>Retraining review</strong><span>{live ? compact(workspace.projectId) : "Illustrative preview"}</span></div>
        <ol className="reviewLifecycle" aria-label="Retraining lifecycle">
          {["Monitor", "Raise alert", "Review proposal", "Compare candidate", "Accept candidate", "Promote"].map((label, index) => (
            <li className={`lifecycleItem ${index < 2 ? "complete" : index === 2 ? "current" : "locked"}`} key={label}><span className="lifecycleIndex">{String(index + 1).padStart(2, "0")}</span><span>{label}</span></li>
          ))}
        </ol>
        <div className="railGuard"><span className="guardIcon">+</span><div><strong>Separated authority</strong><p>A comparison request cannot train, accept, promote, or serve a model.</p></div></div>
      </aside>

      <section className="reviewSurface">
        <header className="reviewTopbar"><div><span className="breadcrumb">Projects / Operate / Retraining review</span><h1>Review the incident before requesting comparison.</h1></div><div className={`modeBadge ${live ? "live" : "preview"}`}><span />{live ? "Live evidence" : "Preview evidence"}</div></header>

        <section className="connectionPanel">
          <div className="connectionIntro"><span className="panelKicker">Development connection</span><h2>Open retained retraining proposals</h2><p>Production identity will replace these local IDs with validated claims and policy-derived roles.</p></div>
          <form className="connectionForm" onSubmit={connect}>
            <label>Organization ID<input autoComplete="off" onChange={(event) => setOrganizationId(event.target.value)} required value={organizationId} /></label>
            <label>Project ID<input autoComplete="off" onChange={(event) => setProjectId(event.target.value)} required value={projectId} /></label>
            <label>Current human actor ID<input autoComplete="off" onChange={(event) => setActorId(event.target.value)} required value={actorId} /></label>
            <button className="loadEvidence" disabled={busy} type="submit">{busy ? "Loading..." : "Load live evidence"}</button>
          </form>
          {live && <button className="previewReset" onClick={() => { setWorkspace(previewRetrainingReview); setLive(false); setRationale(""); }} type="button">Return to preview</button>}
        </section>

        {notice && <div className="reviewNotice" role="status">{notice}</div>}
        {error && <div className="batchError" role="alert">{error}</div>}

        {selected === null ? <section className="emptyReview"><span>0 proposals</span><h2>No retraining proposal evidence yet.</h2><p>Create a monitoring alert evaluation with at least one threshold breach.</p></section> : <>
          <section className="candidateHeading">
            <div><span className="panelKicker">Proposal disposition</span><div className="candidateTitleLine"><h2>{selected.disposition.replaceAll("_", " ")}</h2><span className={`recommendation ${selected.approval.status === "approved" ? "nominate" : "no_go"}`}>{selected.approval.status}</span></div><p>{compact(selected.proposalId)} / report {compact(selected.monitoringReportId)}</p></div>
            <label className="candidateSelect">Proposal<select disabled={busy || workspace.proposals.length < 2} onChange={(event) => void load(event.target.value)} value={selected.proposalId}>{workspace.proposals.map((item) => <option key={item.proposalId} value={item.proposalId}>{compact(item.proposalId)} / {item.disposition}</option>)}</select></label>
          </section>

          <section className="reviewCard">
            <div className="cardHeading"><div><span className="panelKicker">Trigger evidence</span><h3>{selected.alerts.length} typed monitoring alert{selected.alerts.length === 1 ? "" : "s"}</h3></div><span className="gatePill fail">review required</span></div>
            <div className="metricGrid">{selected.alerts.map((item) => <div className="metricCard" key={item.metric}><span>{item.metric.replaceAll("_", " ")}</span><strong>{metric(item.observedValue)}</strong><small>threshold {metric(item.threshold)} / {item.severity}</small></div>)}</div>
          </section>

          <section className="reviewCard">
            <div className="cardHeading"><div><span className="panelKicker">Frozen comparison requirements</span><h3>Incumbent and challenger must share one window</h3></div><span className="approvalStatus pending">evidence plan</span></div>
            <div className="lineageGrid"><div><span>Primary metric</span><strong>{selected.comparison.primaryMetric}</strong></div><div><span>Required improvement</span><strong>{metric(selected.comparison.requiredMaterialityThreshold)}</strong></div><div><span>Minimum labels</span><strong>{selected.comparison.minimumLabeledRowCount}</strong></div><div><span>Coverage floor</span><strong>{percent(selected.comparison.minimumLabelCoverage)}</strong></div><div><span>Latency ceiling</span><strong>{selected.comparison.maximumInferenceLatencyMs} ms</strong></div><div><span>Incumbent</span><strong>{compact(selected.comparison.incumbentModelVersionId)}</strong></div></div>
            <div className="signatureBox"><span>Required gates</span><div><code>shared window: {String(selected.comparison.requiresSharedEvaluationWindow)}</code><code>baseline improvement: {String(selected.comparison.requiresBaselineImprovement)}</code><code>calibration: {String(selected.comparison.requiresCalibration)}</code><code>explanations: {String(selected.comparison.requiresExplanations)}</code><code>candidate acceptance: {String(selected.comparison.requiresCandidateAcceptance)}</code><code>production promotion: {String(selected.comparison.requiresProductionPromotion)}</code></div></div>
          </section>

          <section className="reviewCard">
            <div className="cardHeading"><div><span className="panelKicker">Authority boundary</span><h3>No lifecycle authority is granted here</h3></div><span className="gatePill pass">all false</span></div>
            <div className="lineageGrid"><div><span>Training</span><strong>{String(selected.authority.training)}</strong></div><div><span>Candidate acceptance</span><strong>{String(selected.authority.candidateAcceptance)}</strong></div><div><span>Promotion</span><strong>{String(selected.authority.promotion)}</strong></div><div><span>Traffic</span><strong>{String(selected.authority.traffic)}</strong></div><div><span>Automatic execution</span><strong>{String(selected.authority.automaticExecution)}</strong></div></div>
          </section>

          <section className="reviewCard">
            <div className="cardHeading"><div><span className="panelKicker">ML reviewer decision</span><h3>Request comparison or reject the proposal</h3></div><span className={`approvalStatus ${selected.approval.status}`}>{selected.approval.status}</span></div>
            {selected.approval.status === "pending" && <div className="batchForm"><label>Rationale<textarea maxLength={1000} minLength={12} onChange={(event) => setRationale(event.target.value)} placeholder="Explain why shared-window candidate comparison is or is not justified." rows={4} value={rationale} /></label>{selfReview && <p className="cardFootnote">The proposal requester cannot decide their own approval.</p>}<div className="heroActions"><button className="scoreAction" disabled={!canDecide} onClick={() => void decide("approve")} type="button">Request candidate comparison</button><button className="previewReset" disabled={!canDecide} onClick={() => void decide("reject")} type="button">Reject proposal</button></div><p className="cardFootnote">Approval requests comparison evidence only. A separately governed run, candidate acceptance, and production promotion are still required.</p></div>}
            {selected.decisions.length > 0 && <div className="signatureBox"><span>Immutable decisions</span><div>{selected.decisions.map((item) => <code key={item.decidedBy}>{item.decision} / {compact(item.decidedBy)} / {item.rationale}</code>)}</div></div>}
          </section>

          {selected.approval.status === "approved" && selected.completedComparison === null && <section className="reviewCard">
            <div className="cardHeading"><div><span className="panelKicker">Operations authorization</span><h3>Authorize one bounded training and comparison run</h3></div><span className="approvalStatus pending">separate actor</span></div>
            <div className="batchForm"><label>Operations rationale<textarea maxLength={1000} minLength={12} onChange={(event) => setRationale(event.target.value)} placeholder="Explain why this one training and shared-window comparison run is authorized." rows={4} value={rationale} /></label>{(selfReview || priorReviewer) && <p className="cardFootnote">The proposal requester and its reviewing decision actor cannot authorize execution.</p>}<div className="heroActions"><button className="scoreAction" disabled={!canExecute} onClick={() => void executeComparison()} type="button">Train and compare once</button></div><p className="cardFootnote">Training replays the already-approved preparation evidence. The monitoring window is evaluation-only. This authority cannot accept a candidate, promote a model, or route traffic.</p></div>
          </section>}

          {selected.completedComparison !== null && <section className="reviewCard">
            <div className="cardHeading"><div><span className="panelKicker">Retained shared-window evidence</span><h3>{selected.completedComparison.outcome.replaceAll("_", " ")}</h3></div><span className={`gatePill ${selected.completedComparison.outcome === "comparison_passed" ? "pass" : "fail"}`}>{selected.completedComparison.primaryMetricPassed ? "materiality passed" : "materiality failed"}</span></div>
            <div className="lineageGrid"><div><span>Incumbent ROC AUC</span><strong>{metric(selected.completedComparison.incumbent.rocAuc)}</strong></div><div><span>Challenger ROC AUC</span><strong>{metric(selected.completedComparison.challenger.rocAuc)}</strong></div><div><span>Absolute improvement</span><strong>{metric(selected.completedComparison.absoluteImprovement)}</strong></div><div><span>Shared labeled rows</span><strong>{selected.completedComparison.challenger.rowCount}</strong></div><div><span>Incumbent Brier</span><strong>{metric(selected.completedComparison.incumbent.brierScore)}</strong></div><div><span>Challenger Brier</span><strong>{metric(selected.completedComparison.challenger.brierScore)}</strong></div></div>
            <div className="signatureBox"><span>Derived gates and boundaries</span><div><code>calibration passed: {String(selected.completedComparison.calibrationPassed)}</code><code>latency passed: {String(selected.completedComparison.latencyPassed)}</code><code>explanations passed: {String(selected.completedComparison.explanationPassed)}</code><code>training data: {selected.completedComparison.trainingDataPolicy}</code><code>monitoring used for training: {String(selected.completedComparison.monitoringWindowUsedForTraining)}</code><code>monitoring used for selection: {String(selected.completedComparison.monitoringWindowUsedForSelection)}</code><code>candidate acceptance authority: {String(selected.completedComparison.downstreamAuthority.candidateAcceptance)}</code><code>promotion authority: {String(selected.completedComparison.downstreamAuthority.promotion)}</code><code>traffic authority: {String(selected.completedComparison.downstreamAuthority.traffic)}</code></div></div>
            <p className="cardFootnote">{selected.completedComparison.outcomeReasons.join("; ")} / {selected.completedComparison.selectedModelName} / authorized by {compact(selected.completedComparison.authorizedBy)}</p>
          </section>}

          {selected.completedComparison?.outcome === "comparison_passed" && candidateAcceptance === null && <section className="reviewCard">
            <div className="cardHeading"><div><span className="panelKicker">Candidate nomination</span><h3>Open a separate acceptance review</h3></div><span className="approvalStatus pending">operations requester</span></div>
            <div className="batchForm"><label>Nomination rationale<textarea maxLength={1000} minLength={12} onChange={(event) => setRationale(event.target.value)} placeholder="Explain why the passing shared-window evidence should enter candidate review." rows={4} value={rationale} /></label>{selected.completedComparison.authorizedBy !== actorId.trim() && <p className="cardFootnote">Only the operations actor who authorized this bounded comparison can nominate its challenger.</p>}<div className="heroActions"><button className="scoreAction" disabled={!canNominate} onClick={() => void submitCandidateAction("nominate_candidate")} type="button">Nominate challenger</button></div><p className="cardFootnote">Nomination registers a new candidate model version and opens an ML-review approval. It does not accept, package, promote, or serve the model.</p></div>
          </section>}

          {candidateAcceptance !== null && <section className="reviewCard">
            <div className="cardHeading"><div><span className="panelKicker">Independent candidate acceptance</span><h3>{candidateAcceptance.modelState}</h3></div><span className={`approvalStatus ${candidateAcceptance.status}`}>{candidateAcceptance.status}</span></div>
            <div className="lineageGrid"><div><span>Candidate</span><strong>{compact(candidateAcceptance.candidateId)}</strong></div><div><span>Model version</span><strong>{compact(candidateAcceptance.modelVersionId)}</strong></div><div><span>Requested by</span><strong>{compact(candidateAcceptance.requestedBy)}</strong></div><div><span>Packaging authority</span><strong>{String(candidateAcceptance.packagingAuthorized)}</strong></div><div><span>Promotion authority</span><strong>{String(candidateAcceptance.promotionAuthorized)}</strong></div><div><span>Traffic authority</span><strong>{String(candidateAcceptance.trafficAuthorized)}</strong></div></div>
            {candidateAcceptance.status === "pending" && <div className="batchForm"><label>ML review rationale<textarea maxLength={1000} minLength={12} onChange={(event) => setRationale(event.target.value)} placeholder="Explain whether the retained passing comparison supports candidate acceptance." rows={4} value={rationale} /></label>{candidateAcceptance.requestedBy === actorId.trim() && <p className="cardFootnote">The operations requester cannot decide their own candidate-acceptance request.</p>}<div className="heroActions"><button className="scoreAction" disabled={!canDecideCandidate} onClick={() => void submitCandidateAction("candidate_decision", "approve")} type="button">Accept candidate</button><button className="previewReset" disabled={!canDecideCandidate} onClick={() => void submitCandidateAction("candidate_decision", "reject")} type="button">Reject candidate</button></div><p className="cardFootnote">Acceptance changes only the governed model state. Packaging and production promotion remain separate future actions.</p></div>}
            {candidateAcceptance.decisions.length > 0 && <div className="signatureBox"><span>Immutable acceptance decisions</span><div>{candidateAcceptance.decisions.map((item) => <code key={item.decidedBy}>{item.decision} / {compact(item.decidedBy)} / {item.rationale}</code>)}</div></div>}
          </section>}
        </>}
      </section>
    </main>
  );
}
