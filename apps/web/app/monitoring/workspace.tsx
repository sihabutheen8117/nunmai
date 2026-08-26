"use client";

import { FormEvent, useMemo, useState } from "react";
import type { MonitoringWorkspace as Workspace } from "../../lib/monitoring";
import { previewMonitoringWorkspace } from "../../lib/monitoring";

function requestHeaders(organizationId: string, actorId: string) {
  return {
    "X-Correlation-ID": `monitoring-ui-${crypto.randomUUID()}`,
    "X-Nunmai-Actor-ID": actorId,
    "X-Nunmai-Tenant-ID": organizationId,
  };
}

function percent(value: number) {
  return `${(value * 100).toFixed(1)}%`;
}

function metric(value: number) {
  return value.toFixed(3);
}

function compact(value: string) {
  return value.length <= 20 ? value : `${value.slice(0, 20)}...`;
}

async function errorMessage(response: Response) {
  try {
    return ((await response.json()) as { error?: string }).error ?? "The request was rejected.";
  } catch {
    return "The request was rejected.";
  }
}

export default function MonitoringWorkspace({
  initialWorkspace,
}: {
  initialWorkspace: Workspace;
}) {
  const [workspace, setWorkspace] = useState(initialWorkspace);
  const [live, setLive] = useState(false);
  const [organizationId, setOrganizationId] = useState("");
  const [projectId, setProjectId] = useState("");
  const [actorId, setActorId] = useState("");
  const [jobId, setJobId] = useState(initialWorkspace.jobs[0]?.batchJobId ?? "");
  const [labelBatchId, setLabelBatchId] = useState(
    initialWorkspace.labels[0]?.labelBatchId ?? "",
  );
  const [monitoringReportId, setMonitoringReportId] = useState(
    initialWorkspace.reports[0]?.monitoringReportId ?? "",
  );
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const report = workspace.reports[0] ?? null;
  const evaluation = workspace.alertEvaluations[0] ?? null;
  const labeledJobs = useMemo(
    () => new Set(
      workspace.labels
        .filter((item) => item.cumulativeCoverage >= 1)
        .map((item) => item.batchJobId),
    ),
    [workspace.labels],
  );

  async function connect(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const response = await fetch(
        `/api/monitoring?${new URLSearchParams({ projectId })}`,
        {
          cache: "no-store",
          headers: requestHeaders(organizationId, actorId),
        },
      );
      if (!response.ok) throw new Error(await errorMessage(response));
      const next = (await response.json()) as Workspace;
      const nextLabeled = new Set(
        next.labels
          .filter((item) => item.cumulativeCoverage >= 1)
          .map((item) => item.batchJobId),
      );
      setWorkspace(next);
      setLive(true);
      setJobId(
        next.jobs.find((item) => !nextLabeled.has(item.batchJobId))?.batchJobId ??
          next.jobs[0]?.batchJobId ??
          "",
      );
      setLabelBatchId(next.labels[0]?.labelBatchId ?? "");
      setMonitoringReportId(next.reports[0]?.monitoringReportId ?? "");
      setNotice("Live prediction, label, and monitoring evidence loaded.");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Evidence could not be loaded.");
    } finally {
      setBusy(false);
    }
  }

  async function act(action: "alerts" | "labels" | "report") {
    setBusy(true);
    setError("");
    setNotice("");
    const form = new FormData();
    form.set("action", action);
    form.set("projectId", projectId);
    form.set("idempotencyKey", `${action}-ui-${crypto.randomUUID()}`);
    if (action === "labels" && file !== null) {
      form.set("jobId", jobId);
      form.set("file", file);
    }
    if (action === "report") form.set("labelBatchId", labelBatchId);
    if (action === "alerts") form.set("monitoringReportId", monitoringReportId);
    try {
      const response = await fetch("/api/monitoring", {
        body: form,
        headers: requestHeaders(organizationId, actorId),
        method: "POST",
      });
      if (!response.ok) throw new Error(await errorMessage(response));
      const next = (await response.json()) as Workspace;
      setWorkspace(next);
      setLabelBatchId(next.labels[0]?.labelBatchId ?? "");
      setMonitoringReportId(next.reports[0]?.monitoringReportId ?? "");
      setFile(null);
      setNotice(
        action === "labels"
          ? "Labels were verified and published immutably."
          : action === "report"
            ? "The Evidently report and aggregate metrics were retained."
            : "Typed alert evidence was evaluated; any retraining proposal remains pending review.",
      );
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "The monitoring action failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="reviewApp batchApp">
      <aside className="reviewRail">
        <a className="reviewBrand" href="/" aria-label="Nunmai home">
          <span className="brandMark">N</span><span>Nunmai</span>
        </a>
        <div className="railProject">
          <span className="railLabel">Workspace</span><strong>Monitoring</strong>
          <span>{live ? compact(workspace.projectId) : "Illustrative preview"}</span>
        </div>
        <ol className="reviewLifecycle" aria-label="Prediction lifecycle">
          {["Connect", "Understand", "Approve", "Build", "Score", "Monitor"].map(
            (label, index) => (
              <li className={`lifecycleItem ${index < 5 ? "complete" : "current"}`} key={label}>
                <span className="lifecycleIndex">{String(index + 1).padStart(2, "0")}</span>
                <span>{label}</span>
              </li>
            ),
          )}
        </ol>
        <div className="railGuard"><span className="guardIcon">+</span><div><strong>Delayed outcomes</strong><p>Labels join only through immutable prediction IDs.</p></div></div>
      </aside>

      <section className="reviewSurface">
        <header className="reviewTopbar">
          <div><span className="breadcrumb">Projects / Operate / Monitoring</span><h1>Measure what happened after prediction.</h1></div>
          <div className={`modeBadge ${live ? "live" : "preview"}`}><span />{live ? "Live evidence" : "Preview evidence"}</div>
        </header>

        <section className="connectionPanel">
          <div className="connectionIntro"><span className="panelKicker">Development connection</span><h2>Open retained monitoring evidence</h2><p>Raw rows, prediction values, and labels remain in tenant artifacts; this view receives aggregates only.</p></div>
          <form className="connectionForm" onSubmit={connect}>
            <label>Organization ID<input onChange={(event) => setOrganizationId(event.target.value)} required value={organizationId} /></label>
            <label>Project ID<input onChange={(event) => setProjectId(event.target.value)} required value={projectId} /></label>
            <label>Operator ID<input onChange={(event) => setActorId(event.target.value)} required value={actorId} /></label>
            <button className="loadEvidence" disabled={busy} type="submit">Load evidence</button>
          </form>
          {live && <button className="previewReset" onClick={() => { setWorkspace(previewMonitoringWorkspace); setLive(false); }} type="button">Return to preview</button>}
        </section>

        {notice && <div className="reviewNotice" role="status">{notice}</div>}
        {error && <div className="batchError" role="alert">{error}</div>}

        <section className="batchGrid">
          <article className="reviewCard">
            <div className="cardHeading"><div><span className="panelKicker">Outcome join</span><h3>Upload delayed labels</h3></div><span className="gatePill pass">prediction-ID keyed</span></div>
            <div className="batchForm">
              <label>Successful batch<select onChange={(event) => setJobId(event.target.value)} value={jobId}>{workspace.jobs.map((job) => <option disabled={labeledJobs.has(job.batchJobId)} key={job.batchJobId} value={job.batchJobId}>{compact(job.batchJobId)} / {job.rowCount} rows</option>)}</select></label>
              <label className="fileField">Label CSV<input accept=".csv,text/csv" onChange={(event) => setFile(event.target.files?.[0] ?? null)} type="file" /><span>{file?.name ?? "prediction_id, observed_label, observed_at"}</span></label>
              <button className="scoreAction" disabled={!live || busy || file === null || jobId === ""} onClick={() => act("labels")} type="button">Verify and publish labels</button>
              <p className="cardFootnote">New batches must contain only prediction IDs not present in earlier immutable increments. Fully labeled jobs are closed.</p>
            </div>
          </article>

          <article className="reviewCard">
            <div className="cardHeading"><div><span className="panelKicker">Evidence window</span><h3>Create monitoring report</h3></div><span className="approvalStatus approved">Evidently</span></div>
            <div className="batchForm">
              <label>Label batch<select onChange={(event) => setLabelBatchId(event.target.value)} value={labelBatchId}>{workspace.labels.map((label) => <option key={label.labelBatchId} value={label.labelBatchId}>#{label.sequenceNumber} {compact(label.labelBatchId)} / {percent(label.cumulativeCoverage)} cumulative</option>)}</select></label>
              <button className="scoreAction" disabled={!live || busy || labelBatchId === ""} onClick={() => act("report")} type="button">Run monitoring report</button>
              <p className="cardFootnote">Both label classes are required for ROC AUC and PR AUC. Engine failures return safe codes.</p>
            </div>
          </article>

          <article className="reviewCard">
            <div className="cardHeading"><div><span className="panelKicker">Policy evaluation</span><h3>Evaluate typed alerts</h3></div><span className="approvalStatus pending">proposal only</span></div>
            <div className="batchForm">
              <label>Monitoring report<select onChange={(event) => setMonitoringReportId(event.target.value)} value={monitoringReportId}>{workspace.reports.map((item) => <option key={item.monitoringReportId} value={item.monitoringReportId}>{compact(item.monitoringReportId)} / {percent(item.labelCoverage)} labels</option>)}</select></label>
              <button className="scoreAction" disabled={!live || busy || monitoringReportId === ""} onClick={() => act("alerts")} type="button">Evaluate alert policy</button>
              <p className="cardFootnote">Threshold breaches create review evidence only. Training, promotion, automatic execution, and production traffic remain unauthorized.</p>
            </div>
          </article>
        </section>

        {evaluation !== null && (
          <section className="reviewCard">
            <div className="cardHeading"><div><span className="panelKicker">Latest alert evaluation</span><h3>{evaluation.alerts.length === 0 ? "No thresholds breached" : `${evaluation.alerts.length} typed threshold breach${evaluation.alerts.length === 1 ? "" : "es"}`}</h3></div><span className={`gatePill ${evaluation.alerts.length === 0 ? "pass" : "fail"}`}>{evaluation.alerts.length === 0 ? "within policy" : "review required"}</span></div>
            {evaluation.alerts.length > 0 && <div className="metricGrid">{evaluation.alerts.map((item) => <div className="metricCard" key={item.alertId}><span>{item.metric.replaceAll("_", " ")}</span><strong>{metric(item.observedValue)}</strong><small>threshold {metric(item.threshold)} / {item.severity}</small></div>)}</div>}
            <div className="lineageGrid"><div><span>Evaluation</span><strong>{compact(evaluation.evaluationId)}</strong></div><div><span>Report</span><strong>{compact(evaluation.monitoringReportId)}</strong></div><div><span>Proposal</span><strong>{evaluation.proposal === null ? "not required" : "pending review"}</strong></div><div><span>Execution authority</span><strong>none</strong></div></div>
            {evaluation.proposal !== null && <div className="signatureBox"><span>Proposal-only safety boundary</span><div><code>training: {String(evaluation.proposal.trainingAuthorized)}</code><code>promotion: {String(evaluation.proposal.promotionAuthorized)}</code><code>traffic: {String(evaluation.proposal.trafficAuthorized)}</code><code>automatic execution: {String(evaluation.proposal.automaticExecution)}</code></div></div>}
          </section>
        )}

        {report !== null && (
          <section className="reviewCard">
            <div className="cardHeading"><div><span className="panelKicker">Latest retained report</span><h3>Reference versus current</h3></div><span className={`gatePill ${report.datasetDriftDetected || report.predictionDriftDetected ? "fail" : "pass"}`}>{report.datasetDriftDetected || report.predictionDriftDetected ? "drift detected" : "within drift gates"}</span></div>
            <div className="metricGrid">{report.metrics.map((item) => <div className="metricCard" key={item.metric}><span>{item.metric.replaceAll("_", " ")}</span><strong>{metric(item.currentValue)}</strong><small>reference {metric(item.referenceValue)} / delta {item.delta >= 0 ? "+" : ""}{metric(item.delta)}</small></div>)}</div>
            <div className="lineageGrid"><div><span>Label coverage</span><strong>{percent(report.labelCoverage)}</strong></div><div><span>Drifted features</span><strong>{report.driftedFeatureCount}</strong></div><div><span>Engine</span><strong>Evidently {report.engineVersion}</strong></div><div><span>Report</span><strong>{compact(report.monitoringReportId)}</strong></div></div>
            {report.topFeatures.length > 0 && <div className="signatureBox"><span>Highest feature drift scores</span><div>{report.topFeatures.map((item) => <code key={item.feature}>{item.feature}: {metric(item.score)}</code>)}</div></div>}
          </section>
        )}
      </section>
    </main>
  );
}
