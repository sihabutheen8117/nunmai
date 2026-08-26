# Project Plan Index

Last updated: 2026-08-26 (Asia/Calcutta)

Read this small routing file at the start of repository work. Do not open every plan by default.

## Current state

Use `../Memory/CURRENT_STATE.md` for the implemented state, current verification baseline, blockers, and next work. It supersedes older status statements in the planning sources without changing their historical meaning.

## Planning sources

### `Nunmai_Master_Implementation_Plan.md`

Status: proposed 20-week execution baseline dated 2026-08-24.

Open only when the task concerns:

- MVP required/deferred scope or success measures;
- delivery phases, exit gates, workstreams, ownership, or sequencing;
- repository boundaries, required contracts, or lifecycle state machines;
- testing/release evidence, definition of done, risks, critical path, or change control;
- kickoff decisions or comparison between actual progress and the original roadmap.

For routine implementation inside an already established slice, prefer the current state and the relevant code/product documentation.

### `Nunmai_Predictive_Platform_Final_Architecture (1).docx`

Status: approved architecture recommendation, version 1.0, dated 2026-08-21. It remains the product and architecture baseline.

Open only when the task concerns:

- authoritative architecture intent or full technology rationale;
- embedded diagrams or document-specific review/correction;
- complete lifecycle, deployment, scale, security, governance, or OSS-selection detail not available in current documentation;
- validating a material architectural change or revising the master plan.

Do not open it for routine coding, tests, status reporting, or historical activity lookup.

## Historical evidence

`../Memory/PROJECT_MEMORY.md` is the chronological activity and decision archive. Search it for a date, component, decision, or phrase and read only the matching section plus nearby context. Do not load the complete file unless a task explicitly requires a full-history audit.

## Precedence

1. The architecture document governs approved product and architecture intent.
2. Accepted ADRs and executable contracts govern implemented technical boundaries.
3. The master plan governs the proposed delivery sequence and gates.
4. `CURRENT_STATE.md` reports what is actually implemented and what should happen next.
5. `PROJECT_MEMORY.md` preserves historical evidence and corrections.
