# Guided Model Review UI Slice

Status: implemented development vertical slice

## Purpose

`/model-review` turns retained baseline, candidate, model-card, resource, lineage,
and acceptance evidence into one reviewer-oriented surface. It helps a qualified
human answer a narrow question: does this nominated immutable candidate have
sufficient evidence to advance into packaging validation?

The screen does not deploy or promote a model. It reflects the existing
append-only candidate-acceptance contract and makes that boundary explicit before
a reviewer records a decision.

## Experience

The workspace presents:

- validation and untouched-test ROC AUC beside the retained logistic baseline;
- required materiality, pass/fail state, PR AUC, business-cost context, threshold,
  and test-once evidence;
- the candidate leaderboard and selected model;
- aggregate feature importance without source category values or row-level data;
- retained model-card reasons and its SHA-256 evidence reference;
- time, candidate-count, CPU, memory-soft-limit, latency, and estimated-cost
  evidence;
- plan, prepared dataset, baseline, model, tracking, and artifact lineage; and
- current acceptance state, prior immutable decisions, required reviewer role,
  expiry, and terminal transition state.

The initial page is a visibly labelled, non-persistent illustrative preview so
the product shape can be reviewed without manufacturing database state. Preview
actions are disabled. A development connection form accepts opaque organization,
project, and human reviewer IDs, loads live aggregate evidence, and enables a
decision only for a pending nominated candidate after a substantive rationale is
entered.

## API boundary

The browser calls the same-origin `/api/model-review` Next.js Route Handler. The
handler:

- validates opaque identifiers before any upstream request;
- forwards only the current development tenant, actor, and correlation headers;
- reads the control-plane location from server-only `NUNMAI_API_URL`;
- enforces an HTTP(S)-only, credential-free configured URL and a ten-second
  upstream timeout;
- performs no-store reads of baseline, candidate, and acceptance evidence;
- maps the large engine manifests into a purpose-specific aggregate view model;
- omits artifact locations and all row-level material from the client response;
- supplies only the frozen `ml_reviewer` role on decision submission; and
- returns controlled error messages without exposing upstream exception details.

Production must replace development identity headers with validated token claims
and policy-derived roles. The UI does not persist entered IDs in cookies, browser
storage, or the repository.

## Decision behavior

Approve and reject submit the exact candidate experiment, the human rationale,
and the fixed reviewer role to the existing candidate-acceptance endpoint. The
control plane remains authoritative for self-review, expiry, role, evidence,
idempotency, concurrency, and terminal-state rules. After a successful decision,
the BFF reloads the authoritative project evidence so the UI cannot infer a state
transition locally.

## Verification and limits

TypeScript contract checks and the Next.js production build cover the generated
API boundary, server/client split, static review page, and dynamic BFF route.
Runtime checks verify preview SSR content, invalid-input rejection, controlled
control-plane unavailability, a real empty-project round trip through FastAPI, and
decision-request validation.

The in-app browser was unavailable during this increment, so click-level,
screenshot, and assistive-technology QA remain outstanding. The layout includes
semantic headings, labelled form controls, status announcements, native tables,
focus indicators, keyboard-compatible controls, and responsive desktop/tablet/
mobile rules, but these still require browser-based verification. Calibration,
segments, SHAP, batch scoring, deployment, and monitoring screens remain future
Phase 2/3 work.
