"""Create an organization through an explicit operator-only bootstrap command."""

import argparse
from datetime import UTC, datetime
import os
import re

from nunmai_contracts.governance import (
    AuditAction,
    AuditOutcome,
    ResourceType,
    audit_payload_fingerprint,
)
from nunmai_contracts.identifiers import new_id


ORG_ID = re.compile(r"^org_[0-9a-f-]{36}$")
ACTOR_ID = re.compile(r"^usr_[0-9a-f-]{36}$")


def bootstrap_organization(
    connection: object,
    *,
    organization_id: str,
    name: str,
    actor_id: str,
) -> bool:
    """Create one organization and audit event; return False for an exact retry."""

    if not ORG_ID.fullmatch(organization_id):
        raise ValueError("organization_id must be an opaque org UUID")
    if not ACTOR_ID.fullmatch(actor_id):
        raise ValueError("actor_id must be an opaque human usr UUID")
    normalized_name = name.strip()
    if not normalized_name or len(normalized_name) > 200:
        raise ValueError("organization name must contain 1-200 characters")

    with connection.cursor() as cursor:
        cursor.execute("SELECT name FROM organizations WHERE id = %s", (organization_id,))
        existing = cursor.fetchone()
        if existing is not None:
            if existing[0] != normalized_name:
                raise ValueError("organization ID already exists with a different name")
            return False

        now = datetime.now(UTC)
        event_id = new_id("aud")
        payload_sha256 = audit_payload_fingerprint(
            event_id=event_id,
            organization_id=organization_id,
            actor_id=actor_id,
            action=AuditAction.ORGANIZATION_CREATED,
            resource_type=ResourceType.ORGANIZATION,
            resource_id=organization_id,
            resource_evidence_sha256=None,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=now,
            correlation_id=f"bootstrap:{organization_id}",
            reason_code="operator_bootstrap",
        )
        cursor.execute(
            "INSERT INTO organizations (id, name, created_at) VALUES (%s, %s, %s)",
            (organization_id, normalized_name, now),
        )
        cursor.execute(
            "SELECT set_config('app.current_organization_id', %s, true)",
            (organization_id,),
        )
        cursor.execute(
            """
            INSERT INTO audit_events (
                id, organization_id, actor_id, action, resource_type, resource_id,
                resource_evidence_sha256, outcome, occurred_at, correlation_id,
                reason_code, policy_version, previous_event_id, payload_sha256,
                schema_version
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s
            )
            """,
            (
                event_id,
                organization_id,
                actor_id,
                AuditAction.ORGANIZATION_CREATED,
                ResourceType.ORGANIZATION,
                organization_id,
                None,
                AuditOutcome.SUCCESS,
                now,
                f"bootstrap:{organization_id}",
                "operator_bootstrap",
                None,
                None,
                payload_sha256,
                "1.0.0",
            ),
        )
    return True


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Create one Nunmai organization through an audited operator path."
    )
    parser.add_argument("--organization-id", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--actor-id", required=True)
    return parser.parse_args()


def main() -> None:
    database_url = os.getenv("NUNMAI_DATABASE_URL", "").strip()
    if not database_url:
        raise SystemExit("NUNMAI_DATABASE_URL is required; database URLs are not accepted as CLI arguments")

    import psycopg

    arguments = parse_args()
    with psycopg.connect(database_url) as connection:
        created = bootstrap_organization(
            connection,
            organization_id=arguments.organization_id,
            name=arguments.name,
            actor_id=arguments.actor_id,
        )
    print("Organization created." if created else "Organization already exists; no changes made.")


if __name__ == "__main__":
    main()
