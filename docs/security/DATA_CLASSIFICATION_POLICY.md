# Data Classification and Handling Policy v1

## Purpose

This policy lets Nunmai automate routine data movement and ML execution without
asking a human to inspect every pipeline step. A deterministic evaluator consumes
a classification manifest and a handling request and returns `allow`,
`require_controls`, `require_human_approval`, or `deny`.

The authoritative implementation is
`packages/python/nunmai_contracts/data_classification.py`; generated JSON Schemas
are interoperability artifacts, not a second policy implementation.

## Classification levels

| Level | Typical content | Baseline handling |
| --- | --- | --- |
| Public | Intentionally public information | Purpose-bound handling |
| Internal | Operational fields and ordinary target labels | Tenant scope and access logging |
| Confidential | Business-sensitive data, identifiers, contact/device data, predictions, ambiguous free text | Encryption, retention, workload identity, tenant scope, logging |
| Restricted | Precise location, financial, health, biometric, credentials, authentication | Confidential controls plus purpose-specific authorization and strict prohibitions |

Categories establish a minimum level. A producer may classify a field higher but
cannot downgrade it below that minimum. Overall dataset sensitivity and the
personal-data flag are derived from fields and cannot be supplied inconsistently.

Unknown/free-text fields and detector confidence below 0.90 require review. A
confirmed classification must contain explicit human-confirmation evidence.

## Fixed prohibitions

- Unclassified requested columns fail closed.
- Credentials and authentication values cannot leave ingestion/profiling paths.
- Direct identifiers, contact values, credentials, authentication data, and
  biometrics cannot be model features.
- Target-labelled fields cannot be silently repurposed as features or keys.
- Telemetry and model tracking cannot receive row-level or tokenized customer values.
- External LLMs cannot receive confidential/restricted content or any row values.
- Support access cannot receive unprotected row values.
- A request cannot choose a destination outside the operation's fixed trust zone.

## Controls and approvals

The evaluator returns missing controls so an orchestrator can add safe controls
and evaluate again without human interaction. Examples include tokenization,
encryption, redaction, aggregation, workload identity, retention, access logging,
purpose binding, and tenant scope.

Restricted training/inference/export/support and confidential export require a
current data-use authorization bound to the exact dataset version and operation.
Classification ambiguity remains a separate human-review reason. Authorization
references must ultimately resolve through the immutable approval contracts and
authoritative governance store; the request contract alone is not proof that an
approval exists.

## Integration requirements

- Snapshot publication triggers classification before preparation or training.
- API, orchestrator, workers, serving, export, telemetry, support, and optional LLM
  adapters evaluate the same contract before moving or using data.
- A deny result cannot be overridden by adding controls or approval.
- A require-controls result may be resolved automatically by declaring and
  enforcing every returned control.
- A human-approval result resumes only with current, subject-bound approval evidence.
- Decisions and their request fingerprints are recorded as audit evidence without
  storing source values.
- Environment egress policy remains an additional gate. A data-handling `allow`
  does not enable a destination disabled by the environment topology.
