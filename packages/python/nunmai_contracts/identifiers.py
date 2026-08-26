"""Opaque identifier helpers.

Human-readable names are metadata; they are never authoritative identifiers.
"""

from typing import Literal
from uuid import UUID, uuid4, uuid5

IdentifierPrefix = Literal[
    "org",
    "usr",
    "svc",
    "prj",
    "obj",
    "src",
    "crd",
    "ast",
    "dsv",
    "pro",
    "pln",
    "run",
    "tsk",
    "trn",
    "exp",
    "mdl",
    "dep",
    "prd",
    "lbl",
    "mon",
    "ale",
    "alt",
    "rtp",
    "rcp",
    "rta",
    "rtc",
    "chl",
    "rcc",
    "cls",
    "dhq",
    "bmk",
    "apr",
    "apd",
    "pmt",
    "mst",
    "aud",
]


def new_id(prefix: IdentifierPrefix) -> str:
    """Create a prefixed opaque UUID identifier."""

    return f"{prefix}_{uuid4()}"


IDEMPOTENCY_NAMESPACE = UUID("742d86bf-8b25-46f3-87f3-f827915a57ec")


def idempotent_id(prefix: IdentifierPrefix, *scope: str) -> str:
    """Derive an opaque stable ID for an exact idempotent operation scope."""

    if not scope or any(not item for item in scope):
        raise ValueError("idempotent ID scope cannot be empty")
    return f"{prefix}_{uuid5(IDEMPOTENCY_NAMESPACE, chr(31).join(scope))}"
