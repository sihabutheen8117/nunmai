from pathlib import Path

import pytest

from scripts.migrate import Migration, apply_migrations, load_migrations


class FakeCursor:
    def __init__(self, applied: list[tuple[str, str]] | None = None) -> None:
        self.applied = applied or []
        self.statements: list[tuple[str, object]] = []

    def __enter__(self) -> "FakeCursor":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def execute(self, query: str, params: object = None) -> None:
        self.statements.append((" ".join(query.split()), params))

    def fetchall(self) -> list[tuple[str, str]]:
        return self.applied


class FakeConnection:
    def __init__(self, cursor: FakeCursor) -> None:
        self._cursor = cursor

    def cursor(self) -> FakeCursor:
        return self._cursor


def test_repository_migrations_are_ordered_checksumed_and_transaction_clean() -> None:
    migrations = load_migrations(Path("db/migrations"))

    assert [migration.name for migration in migrations] == [
        "0001_foundation.sql",
        "0002_governance.sql",
        "0003_snapshot_profiles.sql",
        "0004_prediction_designs.sql",
        "0005_prepared_datasets.sql",
        "0006_baseline_experiments.sql",
        "0007_candidate_experiments.sql",
        "0008_candidate_acceptance.sql",
        "0009_model_packages.sql",
        "0010_batch_predictions.sql",
        "0011_durable_batch_execution.sql",
        "0012_delayed_labels_monitoring.sql",
        "0013_incremental_delayed_labels.sql",
        "0014_monitoring_alerts_retraining.sql",
        "0015_retraining_proposal_review.sql",
        "0016_retraining_candidate_comparisons.sql",
        "0017_retraining_runtime_grants.sql",
        "0018_retrained_candidate_acceptance.sql",
        "0019_retrained_model_packages.sql",
        "0020_artifact_orphan_retention.sql",
        "0021_generalize_artifact_orphan_sources.sql",
    ]
    assert all(len(migration.checksum) == 64 for migration in migrations)


def test_incremental_label_migration_is_append_only_private_and_overlap_safe() -> None:
    sql = Path("db/migrations/0013_incremental_delayed_labels.sql").read_text(
        encoding="utf-8"
    )

    assert "DROP CONSTRAINT delayed_labels_one_batch_per_prediction_uq" in sql
    assert "delayed_labels_prediction_sequence_uq" in sql
    assert "delayed_label_memberships_prediction_uq" in sql
    assert "prediction_membership_sha256" in sql
    assert "FORCE ROW LEVEL SECURITY" in sql
    assert "FOR INSERT WITH CHECK" in sql
    assert "CREATE POLICY" in sql
    assert " FOR UPDATE " not in f" {' '.join(sql.split())} "
    assert " FOR DELETE " not in f" {' '.join(sql.split())} "


def test_schema_owned_retraining_tables_grant_only_runtime_append_access() -> None:
    sql = Path("db/migrations/0017_retraining_runtime_grants.sql").read_text(
        encoding="utf-8"
    )
    normalized = f" {' '.join(sql.upper().split())} "

    assert "MONITORING_ALERT_EVALUATIONS" in normalized
    assert "RETRAINING_CANDIDATE_COMPARISONS" in normalized
    assert normalized.count(" GRANT SELECT, INSERT ON TABLE ") == 2
    assert " TO NUNMAI_APP; " in normalized
    assert " UPDATE " not in normalized
    assert " DELETE " not in normalized


def test_retrained_candidate_migration_grants_only_append_access() -> None:
    sql = Path("db/migrations/0018_retrained_candidate_acceptance.sql").read_text(
        encoding="utf-8"
    )
    normalized = f" {' '.join(sql.upper().split())} "

    assert "RETRAINED_CHALLENGER_CANDIDATES" in normalized
    assert "RETRAINED_CANDIDATE_ACCEPTANCE_TRANSITIONS" in normalized
    assert normalized.count(" GRANT SELECT, INSERT ON TABLE ") == 2
    assert " TO NUNMAI_APP; " in normalized
    assert " GRANT UPDATE " not in normalized
    assert " GRANT DELETE " not in normalized


def test_retrained_package_migration_grants_only_append_access() -> None:
    sql = Path("db/migrations/0019_retrained_model_packages.sql").read_text(
        encoding="utf-8"
    )
    normalized = f" {' '.join(sql.upper().split())} "

    assert "RETRAINED_MODEL_PACKAGES" in normalized
    assert normalized.count(" GRANT SELECT, INSERT ON TABLE ") == 1
    assert " TO NUNMAI_APP; " in normalized
    assert " GRANT UPDATE " not in normalized
    assert " GRANT DELETE " not in normalized


def test_migration_runner_applies_new_files_and_records_checksums() -> None:
    cursor = FakeCursor()
    migration = Migration("0001_test.sql", "a" * 64, "CREATE TABLE test (id TEXT);")

    applied = apply_migrations(FakeConnection(cursor), [migration])

    assert applied == ["0001_test.sql"]
    assert any("CREATE TABLE test" in statement for statement, _ in cursor.statements)
    assert cursor.statements[-1][1] == (migration.name, migration.checksum)


def test_migration_runner_is_idempotent_and_rejects_changed_history() -> None:
    migration = Migration("0001_test.sql", "a" * 64, "SELECT 1;")
    unchanged = FakeCursor(applied=[(migration.name, migration.checksum)])
    assert apply_migrations(FakeConnection(unchanged), [migration]) == []

    changed = FakeCursor(applied=[(migration.name, "b" * 64)])
    with pytest.raises(RuntimeError, match="checksum changed"):
        apply_migrations(FakeConnection(changed), [migration])


def test_migration_runner_rejects_missing_applied_files() -> None:
    cursor = FakeCursor(applied=[("0000_removed.sql", "a" * 64)])

    with pytest.raises(RuntimeError, match="files are missing"):
        apply_migrations(
            FakeConnection(cursor),
            [Migration("0001_test.sql", "b" * 64, "SELECT 1;")],
        )
