"""Apply checksum-verified, forward-only PostgreSQL migrations."""

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
from typing import Protocol


MIGRATION_NAME = re.compile(r"^[0-9]{4}_[a-z0-9_]+\.sql$")


@dataclass(frozen=True, slots=True)
class Migration:
    name: str
    checksum: str
    sql: str


class Cursor(Protocol):
    def execute(self, query: str, params: object = None) -> object: ...

    def fetchall(self) -> list[tuple[str, str]]: ...


class Connection(Protocol):
    def cursor(self) -> object: ...


def load_migrations(directory: Path) -> list[Migration]:
    migrations: list[Migration] = []
    for path in sorted(directory.glob("*.sql")):
        if not MIGRATION_NAME.fullmatch(path.name):
            raise ValueError(f"invalid migration filename: {path.name}")
        sql = path.read_text(encoding="utf-8")
        if re.search(r"(?im)^\s*(BEGIN|COMMIT|ROLLBACK)\s*;", sql):
            raise ValueError(f"migration controls its own transaction: {path.name}")
        migrations.append(
            Migration(
                name=path.name,
                checksum=hashlib.sha256(sql.encode("utf-8")).hexdigest(),
                sql=sql,
            )
        )
    if not migrations:
        raise ValueError("no migrations found")
    return migrations


def apply_migrations(connection: object, migrations: list[Migration]) -> list[str]:
    applied_now: list[str] = []
    with connection.cursor() as cursor:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                name TEXT PRIMARY KEY,
                checksum TEXT NOT NULL CHECK (checksum ~ '^[0-9a-f]{64}$'),
                applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )
        cursor.execute("SELECT name, checksum FROM schema_migrations ORDER BY name")
        applied = dict(cursor.fetchall())
        available = {migration.name for migration in migrations}
        missing = sorted(set(applied) - available)
        if missing:
            raise RuntimeError(f"applied migration files are missing: {', '.join(missing)}")

        for migration in migrations:
            existing_checksum = applied.get(migration.name)
            if existing_checksum is not None:
                if existing_checksum != migration.checksum:
                    raise RuntimeError(f"applied migration checksum changed: {migration.name}")
                continue
            cursor.execute(migration.sql)
            cursor.execute(
                "INSERT INTO schema_migrations (name, checksum) VALUES (%s, %s)",
                (migration.name, migration.checksum),
            )
            applied_now.append(migration.name)
    return applied_now


def main() -> None:
    database_url = os.getenv("NUNMAI_DATABASE_URL", "").strip()
    if not database_url:
        raise SystemExit("NUNMAI_DATABASE_URL is required; database URLs are not accepted as CLI arguments")

    import psycopg

    migration_directory = Path(__file__).resolve().parents[1] / "db" / "migrations"
    migrations = load_migrations(migration_directory)
    with psycopg.connect(database_url) as connection:
        applied = apply_migrations(connection, migrations)
    if applied:
        print("Applied migrations: " + ", ".join(applied))
    else:
        print("Database schema is current.")


if __name__ == "__main__":
    main()
