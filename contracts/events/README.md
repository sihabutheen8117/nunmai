# Event contracts

Versioned schemas for lifecycle and integration events live in the generated
contract directory. Phase 0 audit events use `audit-event-v1.schema.json`, a
controlled action/resource/outcome taxonomy, correlation and policy references,
an optional previous-event pointer, and a verified SHA-256 semantic-payload hash.

Database audit rows are append-only for tenant roles. Denied and failed attempts
must be emitted alongside successful changes. Free-form metadata, secrets, raw
exceptions, and connection strings are not valid audit payload fields.

Asynchronous workflow events will be added with explicit idempotency, ordering,
causation, and compatibility rules.
