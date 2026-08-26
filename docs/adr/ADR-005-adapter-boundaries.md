# ADR-005: Adapter interfaces and external-engine isolation

Status: Accepted for Phase 0  
Date: 2026-08-24

## Context

Nunmai uses external engines for ingestion, storage, orchestration, model
training, tracking, serving, and monitoring. Exposing an engine's objects, IDs,
exceptions, or configuration through product contracts would couple the control
plane and user experience to that engine and make replacement unsafe.

Source ingestion is the first critical adapter boundary. CSV/Parquet and
PostgreSQL must produce the same normalized snapshot evidence even though their
discovery, credentials, extraction, and watermark behavior differ.

## Decision

Nunmai owns versioned Pydantic/JSON Schema contracts for source definitions,
discovered assets, snapshot requests, compiled snapshot plans, and published
snapshot manifests. Source adapters implement the `SourceAdapter` protocol and
return only these normalized models.

The initial source kinds are staged CSV/Parquet files and PostgreSQL tables.
PostgreSQL contracts accept credential references and structured table locators;
they never accept plaintext credentials or arbitrary SQL. The MVP limits schema
and table names to a conservative identifier subset. Adapters must use their
driver's identifier-quoting facilities and parameter binding even after contract
validation.

The control plane compiles deterministic, engine-neutral snapshot plans. Artifact
paths contain only opaque tenant, project, dataset-version, and ordinal IDs—not
source table names or uploaded filenames. A successful adapter execution writes
Parquet parts to a private staging location, verifies checksums and counts, then
publishes the immutable `manifest.json` as the commit marker. Existing dataset
version paths cannot be overwritten.

Retrying the same idempotency key and request fingerprint must resolve to the
same dataset version or completed manifest. Reusing a key with a different
fingerprint is a conflict. Partial staging outputs are not published evidence and
may be garbage-collected after the retention window.

Native engine failures are mapped to `AdapterErrorCode` plus a safe message and
retryability flag. Raw exception text, connection strings, secrets, native
objects, and engine-generated identifiers must not cross the adapter boundary or
enter audit/log records.

## Consequences

- dlt is the preferred ingestion implementation but remains replaceable.
- Connector contract tests can be reused for every source implementation.
- Engine upgrades cannot silently change Nunmai manifests or public behavior.
- Credential resolution and object-store atomic publication remain injected
  infrastructure concerns, not serialized source configuration.
- Discovery/extraction implementations and staging cleanup are Phase 1 work;
  Phase 0 establishes their executable boundary and fixtures.
