# Environment topology manifests

These files are validated instances of
`contracts/jsonschema/environment-topology-v1.schema.json`:

- `local.json`: host-run web/API plus loopback-only Docker Compose dependencies;
- `staging.json`: security-parity Kubernetes reference using synthetic data;
- `production.json`: secure hosted-Kubernetes reference that is intentionally not
  release eligible while named product and operational decisions remain open.

Run `python scripts/validate_topologies.py` after any topology change. A service,
network flow, public exposure, external-egress rule, identity/secret mechanism, or
release-gate change is architectural and requires review against ADR-007.

The registry names and SHA-256 values under staging/production are non-deployable
placeholders. Real CI-produced digests, signatures, attestations, service accounts,
regions, and restore evidence must replace them before a production manifest can
set `release_eligible` to `true`.
