"use client";

import { FormEvent, useMemo, useState } from "react";
import type {
  BatchJobEvidence,
  BatchScoringWorkspace as Workspace,
} from "../../lib/batch-scoring";
import { previewBatchWorkspace } from "../../lib/batch-scoring";

type Mode = "preview" | "live";

function compact(value: string, length = 15) {
  return value.length <= length ? value : `${value.slice(0, length)}…`;
}

function bytes(value: number) {
  if (value < 1024) return `${value} B`;
  if (value < 1024 ** 2) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / 1024 ** 2).toFixed(1)} MB`;
}

function formatTime(value: string) {
  const date = new Date(value);
  return Number.isNaN(date.valueOf()) ? value : date.toLocaleString();
}

function rate(value: number) {
  return `${(value * 100).toFixed(1)}%`;
}

function stateLabel(value: string) {
  return value.replaceAll("_", " ");
}

function requestHeaders(organizationId: string, actorId: string) {
  return {
    "X-Correlation-ID": `batch-ui-${crypto.randomUUID()}`,
    "X-Nunmai-Actor-ID": actorId,
    "X-Nunmai-Tenant-ID": organizationId,
  };
}

async function responseError(response: Response) {
  try {
    const payload = (await response.json()) as { error?: string };
    return payload.error ?? "The request was rejected.";
  } catch {
    return "The request was rejected.";
  }
}

const lifecycle = ["Connect", "Understand", "Approve", "Build", "Score"];

export default function BatchScoringWorkspace({
  initialWorkspace,
}: {
  initialWorkspace: Workspace;
}) {
  const [workspace, setWorkspace] = useState(initialWorkspace);
  const [mode, setMode] = useState<Mode>("preview");
  const [organizationId, setOrganizationId] = useState("");
  const [projectId, setProjectId] = useState("");
  const [actorId, setActorId] = useState("");
  const [deploymentId, setDeploymentId] = useState(
    initialWorkspace.packages[0]?.deploymentId ?? "",
  );
  const [entityKeyColumn, setEntityKeyColumn] = useState("customer_id");
  const [eventTimeColumn, setEventTimeColumn] = useState("prediction_time");
  const [file, setFile] = useState<File | null>(null);
  const [selectedJobId, setSelectedJobId] = useState(
    initialWorkspace.jobs[0]?.batchJobId ?? "",
  );
  const [actionRationale, setActionRationale] = useState("");
  const [busy, setBusy] = useState<"connect" | "score" | "download" | "retry" | "cancel" | "reconcile" | null>(null);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");

  const selectedPackage = useMemo(
    () =>
      workspace.packages.find((item) => item.deploymentId === deploymentId) ??
      workspace.packages[0] ??
      null,
    [deploymentId, workspace.packages],
  );
  const selectedJob = useMemo(
    () =>
      workspace.jobs.find((item) => item.batchJobId === selectedJobId) ??
      workspace.jobs[0] ??
      null,
    [selectedJobId, workspace.jobs],
  );

  async function connect(event: FormEvent) {
    event.preventDefault();
    setBusy("connect");
    setError("");
    setNotice("");
    try {
      const query = new URLSearchParams({ projectId });
      const response = await fetch(`/api/batch-scoring?${query}`, {
        cache: "no-store",
        headers: requestHeaders(organizationId, actorId),
      });
      if (!response.ok) throw new Error(await responseError(response));
      const next = (await response.json()) as Workspace;
      setWorkspace(next);
      setMode("live");
      setDeploymentId(next.packages[0]?.deploymentId ?? "");
      setSelectedJobId(next.jobs[0]?.batchJobId ?? "");
      setNotice(
        next.packages.length === 0
          ? "Connected. No validated package is available yet."
          : "Live validated-package and batch evidence loaded.",
      );
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Evidence could not be loaded.");
    } finally {
      setBusy(null);
    }
  }

  async function score(event: FormEvent) {
    event.preventDefault();
    if (mode !== "live" || selectedPackage === null || file === null) return;
    setBusy("score");
    setError("");
    setNotice("");
    const form = new FormData();
    form.set("action", "submit");
    form.set("projectId", projectId);
    form.set("deploymentId", selectedPackage.deploymentId);
    form.set("entityKeyColumn", entityKeyColumn.trim());
    form.set("eventTimeColumn", eventTimeColumn.trim());
    form.set("idempotencyKey", `batch-ui-${crypto.randomUUID()}`);
    form.set("file", file);
    try {
      const response = await fetch("/api/batch-scoring", {
        body: form,
        headers: requestHeaders(organizationId, actorId),
        method: "POST",
      });
      if (!response.ok) throw new Error(await responseError(response));
      const next = (await response.json()) as Workspace;
      setWorkspace(next);
      setSelectedJobId(next.jobs[0]?.batchJobId ?? "");
      const latest = next.jobs[0];
      setNotice(
        latest?.state === "succeeded"
          ? "Batch completed. The immutable output and lineage are ready."
          : `Batch ${latest === undefined ? "was submitted" : stateLabel(latest.state)}. Durable attempt evidence is retained.`,
      );
      setFile(null);
      const input = document.getElementById("batch-file") as HTMLInputElement | null;
      if (input !== null) input.value = "";
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Batch scoring failed.");
    } finally {
      setBusy(null);
    }
  }

  async function controlJob(action: "retry" | "cancel" | "reconcile") {
    if (mode !== "live" || selectedJob === null) return;
    setBusy(action);
    setError("");
    setNotice("");
    const form = new FormData();
    form.set("action", action);
    form.set("projectId", projectId);
    form.set("jobId", selectedJob.batchJobId);
    if (action !== "reconcile") form.set("rationale", actionRationale.trim());
    try {
      const response = await fetch("/api/batch-scoring", {
        body: form,
        headers: requestHeaders(organizationId, actorId),
        method: "POST",
      });
      if (!response.ok) throw new Error(await responseError(response));
      const next = (await response.json()) as Workspace;
      setWorkspace(next);
      setSelectedJobId(selectedJob.batchJobId);
      const updated = next.jobs.find((item) => item.batchJobId === selectedJob.batchJobId);
      setNotice(
        updated === undefined
          ? "Durable batch evidence refreshed."
          : `Batch is now ${stateLabel(updated.state)}.`,
      );
      if (action !== "reconcile") setActionRationale("");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "The batch action failed.");
    } finally {
      setBusy(null);
    }
  }

  async function download(job: BatchJobEvidence) {
    if (mode !== "live") return;
    setBusy("download");
    setError("");
    try {
      const query = new URLSearchParams({
        download: "1",
        jobId: job.batchJobId,
        projectId,
      });
      const response = await fetch(`/api/batch-scoring?${query}`, {
        cache: "no-store",
        headers: requestHeaders(organizationId, actorId),
      });
      if (!response.ok) throw new Error(await responseError(response));
      const objectUrl = URL.createObjectURL(await response.blob());
      const anchor = document.createElement("a");
      anchor.href = objectUrl;
      anchor.download = `${job.batchJobId}-predictions.parquet`;
      anchor.click();
      URL.revokeObjectURL(objectUrl);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "The output could not be downloaded.");
    } finally {
      setBusy(null);
    }
  }

  function resetPreview() {
    setWorkspace(previewBatchWorkspace);
    setMode("preview");
    setDeploymentId(previewBatchWorkspace.packages[0]?.deploymentId ?? "");
    setSelectedJobId(previewBatchWorkspace.jobs[0]?.batchJobId ?? "");
    setNotice("");
    setError("");
    setActionRationale("");
  }

  return (
    <main className="reviewApp batchApp">
      <aside className="reviewRail">
        <a className="reviewBrand" href="/" aria-label="Nunmai home">
          <span className="brandMark" aria-hidden="true">N</span>
          <span>Nunmai</span>
        </a>
        <div className="railProject">
          <span className="railLabel">Workspace</span>
          <strong>Batch scoring</strong>
          <span>{mode === "live" ? compact(workspace.projectId) : "Illustrative preview"}</span>
        </div>
        <ol className="reviewLifecycle" aria-label="Prediction lifecycle">
          {lifecycle.map((label, index) => (
            <li className={`lifecycleItem ${index < 4 ? "complete" : "current"}`} key={label}>
              <span className="lifecycleIndex">{String(index + 1).padStart(2, "0")}</span>
              <span>{label}</span>
            </li>
          ))}
        </ol>
        <div className="railGuard">
          <span className="guardIcon" aria-hidden="true">✓</span>
          <div>
            <strong>Package-bound</strong>
            <p>Every output resolves to one accepted candidate and validated package.</p>
          </div>
        </div>
      </aside>

      <section className="reviewSurface">
        <header className="reviewTopbar">
          <div>
            <span className="breadcrumb">Projects / Build / Batch scoring</span>
            <h1>Score a file. Keep every decision attached.</h1>
          </div>
          <div className={`modeBadge ${mode}`}><span aria-hidden="true" />{mode === "live" ? "Live evidence" : "Preview evidence"}</div>
        </header>

        <section className="connectionPanel" aria-labelledby="batch-connection-heading">
          <div className="connectionIntro">
            <span className="panelKicker">Development connection</span>
            <h2 id="batch-connection-heading">Open retained scoring evidence</h2>
            <p>These local IDs stay in this page. Production identity will come from validated token claims and policy.</p>
          </div>
          <form className="connectionForm" onSubmit={connect}>
            <label>Organization ID<input autoComplete="off" onChange={(event) => setOrganizationId(event.target.value)} placeholder="org_00000000-…" required value={organizationId} /></label>
            <label>Project ID<input autoComplete="off" onChange={(event) => setProjectId(event.target.value)} placeholder="prj_00000000-…" required value={projectId} /></label>
            <label>Operator ID<input autoComplete="off" onChange={(event) => setActorId(event.target.value)} placeholder="usr_00000000-…" required value={actorId} /></label>
            <button className="loadEvidence" disabled={busy !== null} type="submit">{busy === "connect" ? "Loading…" : "Load evidence"}</button>
          </form>
          {mode === "live" && <button className="previewReset" onClick={resetPreview} type="button">Return to preview</button>}
        </section>

        {notice !== "" && <div className="reviewNotice" role="status">{notice}</div>}
        {error !== "" && <div className="batchError" role="alert">{error}</div>}

        <section className="batchGrid">
          <article className="reviewCard batchSetupCard">
            <div className="cardHeading">
              <div><span className="panelKicker">New immutable job</span><h3>Configure the scoring input</h3></div>
              <span className={`gatePill ${selectedPackage === null ? "fail" : "pass"}`}>{selectedPackage === null ? "Package required" : "Package validated"}</span>
            </div>
            {selectedPackage === null ? (
              <div className="batchEmpty"><strong>No validated package</strong><p>Accept and package a candidate before creating predictions.</p></div>
            ) : (
              <form className="batchForm" onSubmit={score}>
                <label>Validated package<select onChange={(event) => setDeploymentId(event.target.value)} value={selectedPackage.deploymentId}>{workspace.packages.map((item) => <option key={item.deploymentId} value={item.deploymentId}>{item.selectedModelName} · {compact(item.deploymentId, 18)}</option>)}</select></label>
                <div className="batchFormRow">
                  <label>Entity key column<input onChange={(event) => setEntityKeyColumn(event.target.value)} required value={entityKeyColumn} /></label>
                  <label>Event time column <small>optional</small><input onChange={(event) => setEventTimeColumn(event.target.value)} value={eventTimeColumn} /></label>
                </div>
                <label className="fileField" htmlFor="batch-file">UTF-8 CSV<input accept=".csv,text/csv" id="batch-file" onChange={(event) => setFile(event.target.files?.[0] ?? null)} required type="file" /><span>{file === null ? "Choose a file up to 10 MB" : `${file.name} · ${bytes(file.size)}`}</span></label>
                <div className="signatureBox">
                  <span>Exact feature signature</span>
                  <div>{selectedPackage.servingInputColumns.map((column) => <code key={column}>{column}</code>)}</div>
                  <p>The CSV must contain these model inputs plus the entity key and optional event time—no undeclared columns.</p>
                </div>
                <button className="scoreAction" disabled={mode !== "live" || file === null || busy !== null} type="submit">{busy === "score" ? "Staging and submitting…" : mode === "live" ? "Start durable batch" : "Connect to enable scoring"}</button>
                <p className="cardFootnote">Batch scoring does not promote a champion or authorize online production traffic.</p>
              </form>
            )}
          </article>

          <article className="reviewCard packageCard">
            <div className="cardHeading"><div><span className="panelKicker">Execution source</span><h3>Validated package</h3></div><span className="approvalStatus approved">accepted</span></div>
            {selectedPackage !== null && <div className="packageFacts">
              <div><span>Model</span><strong>{selectedPackage.selectedModelName}</strong></div>
              <div><span>Threshold</span><strong>{selectedPackage.threshold.toFixed(2)}</strong></div>
              <div><span>Deployment</span><code>{compact(selectedPackage.deploymentId, 24)}</code></div>
              <div><span>Model version</span><code>{compact(selectedPackage.modelVersionId, 24)}</code></div>
              <div className="wide"><span>Linux image digest</span><code>{compact(selectedPackage.imageDigest, 38)}</code></div>
            </div>}
            <div className="guardrailNote">Execution re-verifies the package bundle, embedded model, signature, transformer, service source, and preprocessing source before scoring.</div>
          </article>
        </section>

        <section className="batchHistory" aria-labelledby="batch-history-heading">
          <div className="candidateHeading">
            <div><span className="panelKicker">Retained outputs</span><h2 id="batch-history-heading">Batch history</h2><p>Progress, safe aggregates, download, and exact lineage.</p></div>
            {workspace.jobs.length > 1 && <label className="candidateSelect">Selected job<select onChange={(event) => setSelectedJobId(event.target.value)} value={selectedJob?.batchJobId}>{workspace.jobs.map((job) => <option key={job.batchJobId} value={job.batchJobId}>{formatTime(job.completedAt ?? job.updatedAt)} · {stateLabel(job.state)} · {job.rowCount.toLocaleString()} rows</option>)}</select></label>}
          </div>
          {selectedJob === null ? <div className="emptyReview"><span>No retained jobs</span><h2>Your first batch will appear here.</h2><p>Choose a validated package and submit an exact-signature CSV.</p></div> : <>
            <div className="evidenceKpis batchKpis">
              <article><span>Progress</span><strong>{selectedJob.progress}%</strong><small>{selectedJob.state}</small></article>
              <article><span>Rows</span><strong>{selectedJob.rowCount.toLocaleString()}</strong><small>{selectedJob.executionDurationMs === null ? `${selectedJob.attemptCount} attempt${selectedJob.attemptCount === 1 ? "" : "s"}` : `${selectedJob.executionDurationMs.toLocaleString()} ms`}</small></article>
              <article><span>Positive rate</span><strong>{selectedJob.positivePredictionRate === null ? "Pending" : rate(selectedJob.positivePredictionRate)}</strong><small>{selectedJob.positivePredictionCount === null ? "No output aggregates yet" : `${selectedJob.positivePredictionCount.toLocaleString()} positive`}</small></article>
              <article><span>Output</span><strong>{selectedJob.outputByteSize === null ? "Pending" : bytes(selectedJob.outputByteSize)}</strong><small>{selectedJob.outputByteSize === null ? "No committed output" : "Parquet · immutable"}</small></article>
            </div>
            <div className="batchProgress" aria-label={`${selectedJob.progress}% complete`}><span style={{ width: `${selectedJob.progress}%` }} /></div>
            <div className="reviewGrid batchEvidenceGrid">
              <article className="reviewCard">
                <div className="cardHeading"><div><span className="panelKicker">Durable lifecycle</span><h3>{selectedJob.attemptCount} retained attempt{selectedJob.attemptCount === 1 ? "" : "s"}</h3></div><span className={`gatePill ${selectedJob.state === "succeeded" ? "pass" : selectedJob.state === "failed" || selectedJob.state === "cancelled" ? "fail" : "warn"}`}>{stateLabel(selectedJob.state)}</span></div>
                {selectedJob.attempts.map((attempt) => <div className="batchAttempt" key={attempt.attemptId}><div className="attemptHeading"><strong>Attempt {attempt.attemptNumber}</strong><span>{stateLabel(attempt.state)}</span></div><ol className="transitionList">{attempt.transitions.map((transition) => <li key={`${attempt.attemptId}-${transition.state}`}><span>{transition.state === "failed" ? "!" : "✓"}</span><div><strong>{stateLabel(transition.state)}</strong><small>{formatTime(transition.occurredAt)}</small></div></li>)}</ol>{attempt.failureCode !== null && <p className="attemptFailure">Safe failure code: <code>{attempt.failureCode}</code></p>}</div>)}
                {(selectedJob.retryPermitted || selectedJob.cancellationPermitted) && <label className="batchRationale">Action rationale<textarea maxLength={500} minLength={12} onChange={(event) => setActionRationale(event.target.value)} placeholder="Explain why this retry or cancellation is required." value={actionRationale} /></label>}
                <div className="batchActions">
                  <button className="downloadAction" disabled={mode !== "live" || selectedJob.state !== "succeeded" || busy !== null} onClick={() => download(selectedJob)} type="button">{busy === "download" ? "Preparing download…" : selectedJob.state === "succeeded" ? "Download prediction Parquet" : "Output available after success"}</button>
                  {selectedJob.retryPermitted && <button className="retryAction" disabled={mode !== "live" || actionRationale.trim().length < 12 || busy !== null} onClick={() => controlJob("retry")} type="button">{busy === "retry" ? "Retrying…" : "Retry exact input"}</button>}
                  {selectedJob.cancellationPermitted && <button className="cancelAction" disabled={mode !== "live" || actionRationale.trim().length < 12 || busy !== null} onClick={() => controlJob("cancel")} type="button">{busy === "cancel" ? "Requesting…" : "Request cancellation"}</button>}
                  {!["succeeded", "failed", "cancelled"].includes(selectedJob.state) && <button className="reconcileAction" disabled={mode !== "live" || busy !== null} onClick={() => controlJob("reconcile")} type="button">{busy === "reconcile" ? "Reconciling…" : "Reconcile Dagster state"}</button>}
                </div>
              </article>
              <article className="reviewCard">
                <div className="cardHeading"><div><span className="panelKicker">Privacy-safe telemetry</span><h3>Aggregates only</h3></div><span className="gatePill pass">No raw logs</span></div>
                <div className="packageFacts">
                  <div><span>Input</span><strong>{bytes(selectedJob.inputByteSize)}</strong></div>
                  <div><span>Output</span><strong>{selectedJob.outputByteSize === null ? "Pending" : bytes(selectedJob.outputByteSize)}</strong></div>
                  <div><span>Runtime</span><strong>{selectedJob.runtimeVersion === null ? "Worker pending" : `BentoML ${selectedJob.runtimeVersion}`}</strong></div>
                  <div><span>Event time</span><strong>{selectedJob.eventTimeColumn ?? "Not supplied"}</strong></div>
                </div>
                <p className="cardFootnote">Entity keys and row-level probabilities remain only in tenant-scoped artifacts; this view receives counts, sizes, hashes, and lineage.</p>
              </article>
            </div>
            <details className="lineagePanel" open>
              <summary>Prediction-to-approval lineage</summary>
              <div className="lineageGrid batchLineage">
                <div><span>Batch job</span><code>{selectedJob.batchJobId}</code></div>
                <div><span>Deployment package</span><code>{selectedJob.deploymentId}</code></div>
                <div><span>Model version</span><code>{selectedJob.modelVersionId}</code></div>
                <div><span>Plan version</span><code>{selectedJob.planId ?? "Available after success"}</code></div>
                <div><span>Preparation run</span><code>{selectedJob.preparationRunId ?? "Available after success"}</code></div>
                <div><span>Acceptance approval</span><code>{selectedJob.approvalId ?? "Package-bound"}</code></div>
                <div><span>Acceptance decision</span><code>{selectedJob.acceptanceDecisionId ?? "Package-bound"}</code></div>
                <div><span>Package manifest</span><code>{selectedJob.packageManifestSha256}</code></div>
                <div><span>Input fingerprint</span><code>{selectedJob.inputSha256}</code></div>
                <div><span>Output fingerprint</span><code>{selectedJob.outputSha256 ?? "No committed output"}</code></div>
              </div>
            </details>
          </>}
        </section>
      </section>
    </main>
  );
}
