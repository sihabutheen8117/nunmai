"""Request context dependencies.

The header dependency is development-only. Production identity must derive the
tenant and actor from a validated token and policy decision.
"""

from dataclasses import dataclass

from fastapi import Header


@dataclass(frozen=True, slots=True)
class RequestContext:
    organization_id: str
    actor_id: str
    correlation_id: str


def get_request_context(
    organization_id: str = Header(
        alias="X-Nunmai-Tenant-ID",
        pattern=r"^org_[0-9a-f-]{36}$",
    ),
    actor_id: str = Header(
        default="usr_00000000-0000-4000-8000-000000000001",
        alias="X-Nunmai-Actor-ID",
        pattern=r"^(usr|svc)_[0-9a-f-]{36}$",
    ),
    correlation_id: str = Header(
        default="local-request", alias="X-Correlation-ID", max_length=120
    ),
) -> RequestContext:
    return RequestContext(
        organization_id=organization_id,
        actor_id=actor_id,
        correlation_id=correlation_id,
    )
