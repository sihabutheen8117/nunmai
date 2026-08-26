const lifecycle = [
  { index: "01", label: "Connect", detail: "Immutable data snapshot" },
  { index: "02", label: "Understand", detail: "Profile, semantics, leakage" },
  { index: "03", label: "Approve", detail: "Versioned prediction plan" },
  { index: "04", label: "Build", detail: "Baseline and governed AutoML" },
  { index: "05", label: "Operate", detail: "Deploy, monitor, retrain" },
];

const controls = [
  "Immutable evidence",
  "Human approval gates",
  "Baseline-first evaluation",
  "Tenant-scoped audit",
];

export default function Home() {
  return (
    <main>
      <nav className="nav shell">
        <a className="brand" href="#top" aria-label="Nunmai home">
          <span className="brandMark" aria-hidden="true">N</span>
          <span>Nunmai</span>
        </a>
        <div className="navMeta">
          <span className="statusDot" aria-hidden="true" />
          Phase 3 · governed monitoring and retraining review
        </div>
      </nav>

      <section className="hero shell" id="top">
        <div className="eyebrow">Governed predictive intelligence</div>
        <h1>From structured data<br />to decisions you can defend.</h1>
        <p className="heroCopy">
          Nunmai profiles your data, builds a safe prediction plan, compares models,
          and carries the approved result into production with complete evidence.
        </p>
        <div className="heroActions">
          <a className="primaryAction" href="/batch-scoring">Open batch scoring</a>
          <a className="secondaryAction" href="/monitoring">Open monitoring</a>
          <a className="secondaryAction" href="/model-review">Review a candidate</a>
          <a className="secondaryAction" href="/retraining-review">Review retraining</a>
          <a className="secondaryAction" href="#workflow">Explore the workflow</a>
          <a className="secondaryAction" href="http://127.0.0.1:8000/docs">Open API contract</a>
        </div>
        <div className="heroPanel" aria-label="Platform status summary">
          <div>
            <span className="metricLabel">Current slice</span>
            <strong>Alert and retraining review evidence</strong>
          </div>
          <div>
            <span className="metricLabel">First objective</span>
            <strong>Classification first</strong>
          </div>
          <div>
            <span className="metricLabel">Control model</span>
            <strong>Human governed</strong>
          </div>
        </div>
      </section>

      <section className="workflow shell" id="workflow">
        <div className="sectionHeading">
          <div>
            <span className="eyebrow">One traceable lifecycle</span>
            <h2>Every prediction keeps its evidence.</h2>
          </div>
          <p>Data, plan, code, model, approval, deployment, and monitoring versions remain linked.</p>
        </div>
        <div className="lifecycleGrid">
          {lifecycle.map((stage) => (
            <article className="stage" key={stage.index}>
              <span>{stage.index}</span>
              <h3>{stage.label}</h3>
              <p>{stage.detail}</p>
            </article>
          ))}
        </div>
      </section>

      <section className="principles">
        <div className="shell principlesInner">
          <div>
            <span className="eyebrow light">Built for accountable automation</span>
            <h2>Rules establish safety.<br />AI assists within the contract.</h2>
          </div>
          <ul>
            {controls.map((control) => <li key={control}>{control}</li>)}
          </ul>
        </div>
      </section>

      <footer className="shell footer">
        <span>Nunmai Private Limited</span>
        <span>Phase 3 / v0.1.0</span>
      </footer>
    </main>
  );
}
