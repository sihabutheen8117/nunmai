# ADR-003: Schema-constrained and versioned PipelinePlan

Status: Accepted for Phase 0  
Date: 2026-08-24

## Context

Nunmai must automate preparation and modelling without executing unrestricted generated code. The same approved intent must drive training and inference preprocessing.

## Decision

`PipelinePlan` is a versioned Pydantic and JSON Schema contract. It contains the objective, snapshot, split, typed preparation operators, quality rules, feature definitions, training budget, evaluation gates, deployment specification, and monitoring policy.

The contract forbids unknown fields and unknown operators. Deterministic rules produce the initial evidence and safe defaults. An optional LLM may return only a schema-valid proposal. Policy validation and explicit approval occur before execution.

Approved plan versions are immutable. User edits create a new version. Dagster compiles the same plan and operator definitions for training and inference.

## Consequences

- Plans are diffable, testable, auditable, and provider-neutral.
- Schema migrations and compatibility tests are mandatory.
- Adding an operator requires implementation, parity tests, risk classification, and schema release.
- Free-form code is outside the MVP execution model.

