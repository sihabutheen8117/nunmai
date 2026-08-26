import pytest

from scripts.bootstrap_organization import bootstrap_organization


class FakeCursor:
    def __init__(self, existing: tuple[str] | None = None) -> None:
        self.existing = existing
        self.statements: list[tuple[str, object]] = []

    def __enter__(self) -> "FakeCursor":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def execute(self, query: str, params: object = None) -> None:
        self.statements.append((" ".join(query.split()), params))

    def fetchone(self) -> tuple[str] | None:
        return self.existing


class FakeConnection:
    def __init__(self, cursor: FakeCursor) -> None:
        self._cursor = cursor

    def cursor(self) -> FakeCursor:
        return self._cursor


ORG_ID = "org_11111111-1111-4111-8111-111111111111"
ACTOR_ID = "usr_88888888-8888-4888-8888-888888888888"


def test_bootstrap_creates_organization_then_sets_tenant_and_audits() -> None:
    cursor = FakeCursor()

    created = bootstrap_organization(
        FakeConnection(cursor),
        organization_id=ORG_ID,
        name="Design Partner",
        actor_id=ACTOR_ID,
    )

    assert created is True
    statements = [statement for statement, _ in cursor.statements]
    organization_insert = next(
        index for index, statement in enumerate(statements) if "INSERT INTO organizations" in statement
    )
    tenant_context = next(
        index for index, statement in enumerate(statements) if "set_config" in statement
    )
    audit_insert = next(
        index for index, statement in enumerate(statements) if "INSERT INTO audit_events" in statement
    )
    assert organization_insert < tenant_context < audit_insert


def test_bootstrap_exact_retry_is_a_no_op_but_name_conflict_fails() -> None:
    existing = FakeCursor(existing=("Design Partner",))
    assert (
        bootstrap_organization(
            FakeConnection(existing),
            organization_id=ORG_ID,
            name="Design Partner",
            actor_id=ACTOR_ID,
        )
        is False
    )
    assert len(existing.statements) == 1

    conflict = FakeCursor(existing=("Existing Name",))
    with pytest.raises(ValueError, match="different name"):
        bootstrap_organization(
            FakeConnection(conflict),
            organization_id=ORG_ID,
            name="New Name",
            actor_id=ACTOR_ID,
        )
