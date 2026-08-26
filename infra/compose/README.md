# Local platform dependencies

This Compose profile provides only the shared dependencies needed by Nunmai's
first vertical slice. Application processes continue to run on the host while
they are changing quickly.

| Dependency | Loopback endpoint | Durable state |
| --- | --- | --- |
| PostgreSQL | `127.0.0.1:5432` | `nunmai-postgres` volume |
| S3-compatible object storage | `http://127.0.0.1:8333` | `nunmai-object-storage` volume |
| Dagster web UI | `http://127.0.0.1:3001` | dedicated PostgreSQL database |
| MLflow tracking | `http://127.0.0.1:5000` | dedicated PostgreSQL database and S3 bucket |
| Batch scoring worker | internal gRPC `batch-worker:4000` | PostgreSQL and S3 evidence |

Start and inspect the profile with:

```powershell
docker compose -f infra\compose\docker-compose.yml config
docker compose -f infra\compose\docker-compose.yml up -d --wait
docker compose -f infra\compose\docker-compose.yml ps
```

Stop it without deleting data with:

```powershell
docker compose -f infra\compose\docker-compose.yml down
```

The bootstrap SQL and bucket initializer run only for a fresh PostgreSQL volume
and idempotently for object storage, respectively. If a PostgreSQL volume predates
the Dagster and MLflow databases, review and apply an explicit migration; do not
delete the volume as an automatic repair.

## Boundary and safety notes

- SeaweedFS supplies an Apache-2.0, actively maintained S3-compatible local
  boundary. MinIO was not adopted because its community repository is archived,
  source-only, and AGPL-3.0; production storage remains replaceable through S3.
- The fixed object-storage and database credentials are public development
  fixtures. The profile has no TLS and is never release-eligible.
- All published ports bind to loopback. Service traffic uses the isolated `data`
  network; declared host-facing services also join `loopback-access`, because a
  Docker `internal` network intentionally has no connection to host interfaces.
  The bucket initializer joins both networks because SeaweedFS advertises its
  default-gateway address to its administrative shell. It is bounded by 30-second
  command timeouts and exits after idempotent initialization. Object storage has
  no anonymous identity.
- Dagster loads the `nunmai_batch_worker` gRPC code location. The worker has no
  host port and carries only the internal PostgreSQL/S3/Dagster configuration
  needed to reload authoritative evidence and execute opaque-ID commands.
- MLflow stores metadata in its own PostgreSQL database and proxies artifacts to
  the `nunmai-artifacts` bucket; clients do not require direct bucket credentials.
- `security/container-images.json` records selected tags and outstanding image
  gates. Release builds require immutable digests, SBOMs, vulnerability scans,
  and signature/provenance verification.

## Local runtime verification

On 2026-08-25, Docker Desktop 4.87.0 with Linux/AMD64 Engine 29.7.2 started this
profile from clean volumes. PostgreSQL, SeaweedFS, Dagster web/daemon, and MLflow
became healthy; bucket initialization succeeded on both first start and replay;
and all four documented loopback endpoints were reachable.

By 2026-08-26 the local profile had applied and verified migrations through 0021
with the schema-owner role. An immediate rerun was idempotent, and application
verification used the non-superuser `nunmai_app` role. All four live integrations
passed: cross-tenant RLS, signed S3 behavior, the bounded retraining lifecycle
through accepted-retrained packaging, and exact artifact-orphan deletion plus its
terminal resolution. Nunmai's signed S3 adapter passed conditional creation,
identical retry, read/existence, conflicting-write rejection, and SHA-256/ETag
`If-Match`-guarded deletion against SeaweedFS. Dagster GraphQL returned version
1.13.15 with the intentionally empty repository connection, and Nunmai's MLflow
REST transport created and reloaded a metadata-only smoke experiment. The pinned
batch-scoring image then loaded as a healthy code location, trained and packaged a
synthetic non-production AutoGluon candidate, and completed a fresh 24-row Dagster
run through PostgreSQL and SeaweedFS with transitions
`submitted -> queued -> running -> succeeded`. A separate network-disabled check
called the generated BentoML `/v1/predict` service and matched source/batch/HTTP
probabilities exactly.

This is local development evidence, not release provenance. The profile still has
public fixture credentials, no TLS, no backup/restore evidence, no production
identity/policy boundary, and tag-based rather than digest-pinned dependency images.
