from pathlib import Path


MIGRATION = Path("db/migrations/0001_foundation.sql")
GOVERNANCE_MIGRATION = Path("db/migrations/0002_governance.sql")
SNAPSHOT_MIGRATION = Path("db/migrations/0003_snapshot_profiles.sql")
PREDICTION_DESIGN_MIGRATION = Path("db/migrations/0004_prediction_designs.sql")
PREPARED_DATASET_MIGRATION = Path("db/migrations/0005_prepared_datasets.sql")
BASELINE_EXPERIMENT_MIGRATION = Path("db/migrations/0006_baseline_experiments.sql")
CANDIDATE_EXPERIMENT_MIGRATION = Path("db/migrations/0007_candidate_experiments.sql")
CANDIDATE_ACCEPTANCE_MIGRATION = Path("db/migrations/0008_candidate_acceptance.sql")
MODEL_PACKAGES_MIGRATION = Path("db/migrations/0009_model_packages.sql")
BATCH_PREDICTIONS_MIGRATION = Path("db/migrations/0010_batch_predictions.sql")
DURABLE_BATCH_MIGRATION = Path("db/migrations/0011_durable_batch_execution.sql")
MONITORING_MIGRATION = Path("db/migrations/0012_delayed_labels_monitoring.sql")
INCREMENTAL_LABELS_MIGRATION = Path(
    "db/migrations/0013_incremental_delayed_labels.sql"
)
MONITORING_ALERTS_MIGRATION = Path(
    "db/migrations/0014_monitoring_alerts_retraining.sql"
)
RETRAINING_REVIEW_MIGRATION = Path(
    "db/migrations/0015_retraining_proposal_review.sql"
)
RETRAINING_COMPARISON_MIGRATION = Path(
    "db/migrations/0016_retraining_candidate_comparisons.sql"
)
RETRAINED_ACCEPTANCE_MIGRATION = Path(
    "db/migrations/0018_retrained_candidate_acceptance.sql"
)
RETRAINED_PACKAGES_MIGRATION = Path(
    "db/migrations/0019_retrained_model_packages.sql"
)
ARTIFACT_RETENTION_MIGRATION = Path(
    "db/migrations/0020_artifact_orphan_retention.sql"
)
ARTIFACT_RETENTION_SOURCES_MIGRATION = Path(
    "db/migrations/0021_generalize_artifact_orphan_sources.sql"
)


def test_tenant_tables_force_rls_with_read_and_write_checks() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")

    for table in ("projects", "audit_events"):
        assert f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY" in sql
        assert f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY" in sql
        assert f"CREATE POLICY {table}_tenant_isolation ON {table}" in sql

    assert sql.count("current_setting('app.current_organization_id', true)") == 4
    assert sql.count("WITH CHECK") == 2


def test_governance_tables_force_rls_and_append_only_evidence_has_no_update_policy() -> None:
    sql = GOVERNANCE_MIGRATION.read_text(encoding="utf-8")

    for table in (
        "approval_requests",
        "approval_decisions",
        "model_versions",
        "model_aliases",
        "promotion_events",
    ):
        assert f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY" in sql
        assert f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY" in sql

    for append_only_table in (
        "audit_events",
        "approval_requests",
        "approval_decisions",
        "promotion_events",
    ):
        assert f"CREATE POLICY {append_only_table}_tenant_select" in sql
        assert f"CREATE POLICY {append_only_table}_tenant_insert" in sql
        assert f"CREATE POLICY {append_only_table}_tenant_update" not in sql

    assert "DROP POLICY audit_events_tenant_isolation" in sql
    assert "payload_sha256" in sql
    assert "UNIQUE (organization_id, idempotency_key)" in sql


def test_snapshot_profile_evidence_is_immutable_and_forced_rls() -> None:
    sql = SNAPSHOT_MIGRATION.read_text(encoding="utf-8")

    assert "ALTER TABLE snapshot_profiles ENABLE ROW LEVEL SECURITY" in sql
    assert "ALTER TABLE snapshot_profiles FORCE ROW LEVEL SECURITY" in sql
    assert "CREATE POLICY snapshot_profiles_tenant_select" in sql
    assert "CREATE POLICY snapshot_profiles_tenant_insert" in sql
    assert "snapshot_profiles_tenant_update" not in sql
    assert "UNIQUE (organization_id, project_id, idempotency_key)" in sql
    assert "snapshot_manifest_sha256" in sql
    assert "profile_sha256" in sql


def test_prediction_designs_are_immutable_forced_rls_and_approval_linked() -> None:
    sql = PREDICTION_DESIGN_MIGRATION.read_text(encoding="utf-8")

    assert "ALTER TABLE prediction_designs ENABLE ROW LEVEL SECURITY" in sql
    assert "ALTER TABLE prediction_designs FORCE ROW LEVEL SECURITY" in sql
    assert "CREATE POLICY prediction_designs_tenant_select" in sql
    assert "CREATE POLICY prediction_designs_tenant_insert" in sql
    assert "prediction_designs_tenant_update" not in sql
    assert "REFERENCES snapshot_profiles" in sql
    assert "REFERENCES approval_requests" in sql
    assert "UNIQUE (organization_id, project_id, idempotency_key)" in sql


def test_prepared_datasets_are_immutable_forced_rls_and_evidence_linked() -> None:
    sql = PREPARED_DATASET_MIGRATION.read_text(encoding="utf-8")

    assert "ALTER TABLE prepared_datasets ENABLE ROW LEVEL SECURITY" in sql
    assert "ALTER TABLE prepared_datasets FORCE ROW LEVEL SECURITY" in sql
    assert "CREATE POLICY prepared_datasets_tenant_select" in sql
    assert "CREATE POLICY prepared_datasets_tenant_insert" in sql
    assert "prepared_datasets_tenant_update" not in sql
    assert "REFERENCES prediction_designs" in sql
    assert "REFERENCES snapshot_profiles" in sql
    assert "REFERENCES approval_requests" in sql
    assert "UNIQUE (organization_id, project_id, idempotency_key)" in sql
    assert "'preparation.completed'" in sql


def test_baseline_experiments_are_immutable_forced_rls_and_lineage_linked() -> None:
    sql = BASELINE_EXPERIMENT_MIGRATION.read_text(encoding="utf-8")

    assert "ALTER TABLE baseline_experiments ENABLE ROW LEVEL SECURITY" in sql
    assert "ALTER TABLE baseline_experiments FORCE ROW LEVEL SECURITY" in sql
    assert "CREATE POLICY baseline_experiments_tenant_select" in sql
    assert "CREATE POLICY baseline_experiments_tenant_insert" in sql
    assert "baseline_experiments_tenant_update" not in sql
    assert "REFERENCES prepared_datasets" in sql
    assert "REFERENCES prediction_designs" in sql
    assert "REFERENCES model_versions" in sql
    assert "UNIQUE (organization_id, preparation_run_id)" in sql


def test_candidate_experiments_are_immutable_forced_rls_and_governance_linked() -> None:
    sql = CANDIDATE_EXPERIMENT_MIGRATION.read_text(encoding="utf-8")

    assert "ALTER TABLE candidate_experiments ENABLE ROW LEVEL SECURITY" in sql
    assert "ALTER TABLE candidate_experiments FORCE ROW LEVEL SECURITY" in sql
    assert "CREATE POLICY candidate_experiments_tenant_select" in sql
    assert "CREATE POLICY candidate_experiments_tenant_insert" in sql
    assert "candidate_experiments_tenant_update" not in sql
    assert "REFERENCES baseline_experiments" in sql
    assert "REFERENCES prepared_datasets" in sql
    assert "REFERENCES prediction_designs" in sql
    assert "REFERENCES model_versions" in sql
    assert "REFERENCES approval_requests" in sql
    assert "UNIQUE (organization_id, project_id, baseline_experiment_id)" in sql


def test_candidate_acceptance_transitions_are_immutable_rls_and_lineage_linked() -> None:
    sql = CANDIDATE_ACCEPTANCE_MIGRATION.read_text(encoding="utf-8")

    assert "ALTER TABLE candidate_acceptance_transitions ENABLE ROW LEVEL SECURITY" in sql
    assert "ALTER TABLE candidate_acceptance_transitions FORCE ROW LEVEL SECURITY" in sql
    assert "CREATE POLICY candidate_acceptance_transitions_tenant_select" in sql
    assert "CREATE POLICY candidate_acceptance_transitions_tenant_insert" in sql
    assert "candidate_acceptance_transitions_tenant_update" not in sql
    assert "REFERENCES candidate_experiments" in sql
    assert "REFERENCES model_versions" in sql
    assert "REFERENCES approval_requests" in sql
    assert "REFERENCES approval_decisions" in sql
    assert "UNIQUE (organization_id, project_id, model_version_id)" in sql
    assert "action = 'accept' AND to_state = 'accepted'" in sql


def test_model_packages_are_immutable_rls_and_accepted_candidate_linked() -> None:
    sql = MODEL_PACKAGES_MIGRATION.read_text(encoding="utf-8")

    assert "ALTER TABLE model_packages ENABLE ROW LEVEL SECURITY" in sql
    assert "ALTER TABLE model_packages FORCE ROW LEVEL SECURITY" in sql
    assert "CREATE POLICY model_packages_tenant_select" in sql
    assert "CREATE POLICY model_packages_tenant_insert" in sql
    assert "model_packages_tenant_update" not in sql
    assert "REFERENCES candidate_experiments" in sql
    assert "REFERENCES candidate_acceptance_transitions" in sql
    assert "REFERENCES model_versions" in sql
    assert "REFERENCES prepared_datasets" in sql
    assert "UNIQUE (organization_id, project_id, model_version_id)" in sql
    assert "'deployment.packaged'" in sql


def test_batch_predictions_are_immutable_rls_and_package_linked() -> None:
    sql = BATCH_PREDICTIONS_MIGRATION.read_text(encoding="utf-8")

    assert "ALTER TABLE batch_prediction_jobs ENABLE ROW LEVEL SECURITY" in sql
    assert "ALTER TABLE batch_prediction_jobs FORCE ROW LEVEL SECURITY" in sql
    assert "CREATE POLICY batch_prediction_jobs_tenant_select" in sql
    assert "CREATE POLICY batch_prediction_jobs_tenant_insert" in sql
    assert "batch_prediction_jobs_tenant_update" not in sql
    assert "REFERENCES model_packages" in sql
    assert "REFERENCES model_versions" in sql
    assert "UNIQUE (organization_id, project_id, idempotency_key)" in sql
    assert "'prediction.batch_completed'" in sql


def test_durable_batch_attempt_evidence_is_append_only_rls_and_retry_bounded() -> None:
    sql = DURABLE_BATCH_MIGRATION.read_text(encoding="utf-8")

    for table in (
        "batch_prediction_submissions",
        "batch_prediction_attempt_transitions",
    ):
        assert f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY" in sql
        assert f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY" in sql
        assert f"CREATE POLICY {table}_tenant_select" in sql
        assert f"CREATE POLICY {table}_tenant_insert" in sql
        assert f"{table}_tenant_update" not in sql
    assert "attempt_number BETWEEN 1 AND 3" in sql
    assert "REFERENCES batch_prediction_submissions" in sql
    assert "UNIQUE (organization_id, project_id, idempotency_key)" in sql
    assert "'prediction.batch_failed'" in sql
    assert "'prediction.batch_cancellation_requested'" in sql


def test_delayed_labels_and_monitoring_reports_are_immutable_rls_and_lineage_linked() -> None:
    sql = MONITORING_MIGRATION.read_text(encoding="utf-8")

    for table in ("delayed_label_batches", "monitoring_reports"):
        assert f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY" in sql
        assert f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY" in sql
        assert f"CREATE POLICY {table}_tenant_select" in sql
        assert f"CREATE POLICY {table}_tenant_insert" in sql
        assert f"{table}_tenant_update" not in sql
    assert "REFERENCES batch_prediction_jobs" in sql
    assert "REFERENCES delayed_label_batches" in sql
    assert "UNIQUE (organization_id, project_id, batch_job_id)" in sql
    assert "UNIQUE (organization_id, project_id, label_batch_id)" in sql
    assert "'label.batch_ingested'" in sql
    assert "'monitoring.report_created'" in sql


def test_incremental_label_memberships_are_private_append_only_and_unique() -> None:
    sql = INCREMENTAL_LABELS_MIGRATION.read_text(encoding="utf-8")

    assert "DROP CONSTRAINT delayed_labels_one_batch_per_prediction_uq" in sql
    assert "delayed_labels_prediction_sequence_uq" in sql
    assert "ALTER TABLE delayed_label_memberships ENABLE ROW LEVEL SECURITY" in sql
    assert "ALTER TABLE delayed_label_memberships FORCE ROW LEVEL SECURITY" in sql
    assert "CREATE POLICY delayed_label_memberships_tenant_select" in sql
    assert "CREATE POLICY delayed_label_memberships_tenant_insert" in sql
    assert "delayed_label_memberships_tenant_update" not in sql
    assert "delayed_label_memberships_tenant_delete" not in sql
    assert "delayed_label_memberships_prediction_uq" in sql
    assert "prediction_membership_sha256" in sql


def test_monitoring_alert_evaluations_are_append_only_rls_and_proposal_gated() -> None:
    sql = MONITORING_ALERTS_MIGRATION.read_text(encoding="utf-8")

    assert "ALTER TABLE monitoring_alert_evaluations ENABLE ROW LEVEL SECURITY" in sql
    assert "ALTER TABLE monitoring_alert_evaluations FORCE ROW LEVEL SECURITY" in sql
    assert "CREATE POLICY monitoring_alert_evaluations_tenant_select" in sql
    assert "CREATE POLICY monitoring_alert_evaluations_tenant_insert" in sql
    assert "monitoring_alert_evaluations_tenant_update" not in sql
    assert "monitoring_alerts_one_per_report_uq" in sql
    assert "REFERENCES monitoring_reports" in sql
    assert "REFERENCES prediction_designs" in sql
    assert "REFERENCES approval_requests" in sql
    assert "'retraining_proposal'" in sql
    assert "'monitoring.alerts_evaluated'" in sql
    assert "'retraining.proposal_created'" in sql


def test_retraining_proposals_resolve_to_one_alert_evaluation() -> None:
    sql = RETRAINING_REVIEW_MIGRATION.read_text(encoding="utf-8")

    assert "monitoring_alerts_proposal_organization_uq" in sql
    assert "UNIQUE (proposal_id, organization_id)" in sql
    assert "UPDATE monitoring_alert_evaluations" not in sql


def test_retraining_comparisons_are_private_append_only_and_authority_bounded() -> None:
    sql = RETRAINING_COMPARISON_MIGRATION.read_text(encoding="utf-8")

    table = "retraining_candidate_comparisons"
    assert f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY" in sql
    assert f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY" in sql
    assert f"CREATE POLICY {table}_tenant_select" in sql
    assert f"CREATE POLICY {table}_tenant_insert" in sql
    assert f"{table}_tenant_update" not in sql
    assert f"{table}_tenant_delete" not in sql
    assert "retraining_comparisons_one_per_proposal_uq" in sql
    assert "REFERENCES monitoring_alert_evaluations" in sql
    assert "REFERENCES monitoring_reports" in sql
    assert "REFERENCES prepared_datasets" in sql
    assert "REFERENCES batch_prediction_jobs" in sql
    assert "REFERENCES model_packages" in sql
    assert "authorization_manifest JSONB NOT NULL" in sql
    assert "'retraining.execution_authorized'" in sql
    assert "'retraining.comparison_completed'" in sql


def test_retrained_candidates_and_acceptance_are_private_and_append_only() -> None:
    sql = RETRAINED_ACCEPTANCE_MIGRATION.read_text(encoding="utf-8")

    for table in (
        "retrained_challenger_candidates",
        "retrained_candidate_acceptance_transitions",
    ):
        assert f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY" in sql
        assert f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY" in sql
        assert f"CREATE POLICY {table}_tenant_select" in sql
        assert f"CREATE POLICY {table}_tenant_insert" in sql
        assert f"{table}_tenant_update" not in sql
        assert f"{table}_tenant_delete" not in sql
    assert "REFERENCES retraining_candidate_comparisons" in sql
    assert "REFERENCES model_versions" in sql
    assert "REFERENCES approval_requests" in sql
    assert "REFERENCES approval_decisions" in sql
    assert "retrained_candidates_comparison_uq" in sql
    assert "retrained_acceptance_action_shape_ck" in sql


def test_retrained_packages_are_private_immutable_and_acceptance_linked() -> None:
    sql = RETRAINED_PACKAGES_MIGRATION.read_text(encoding="utf-8")
    table = "retrained_model_packages"

    assert f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY" in sql
    assert f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY" in sql
    assert f"CREATE POLICY {table}_tenant_select" in sql
    assert f"CREATE POLICY {table}_tenant_insert" in sql
    assert f"{table}_tenant_update" not in sql
    assert f"{table}_tenant_delete" not in sql
    assert "REFERENCES retrained_challenger_candidates" in sql
    assert "REFERENCES retraining_candidate_comparisons" in sql
    assert "REFERENCES retrained_candidate_acceptance_transitions" in sql
    assert "REFERENCES model_packages" in sql
    assert "REFERENCES prepared_datasets" in sql
    assert "retrained_packages_model_uq" in sql
    assert "retrained_packages_tenant_idempotency_uq" in sql


def test_artifact_orphan_ledger_is_append_only_rls_and_retention_bounded() -> None:
    sql = ARTIFACT_RETENTION_MIGRATION.read_text(encoding="utf-8")

    for table in ("artifact_orphan_candidates", "artifact_orphan_resolutions"):
        assert f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY" in sql
        assert f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY" in sql
        assert f"CREATE POLICY {table}_tenant_select" in sql
        assert f"CREATE POLICY {table}_tenant_insert" in sql
        assert f"{table}_tenant_update" not in sql
        assert f"{table}_tenant_delete" not in sql
    assert "delete_after >= discovered_at + INTERVAL '24 hours'" in sql
    assert "artifact_orphan_resolutions_one_per_candidate_uq" in sql
    assert "artifact_deleted = (outcome = 'deleted')" in sql
    assert "artifact.orphan_registered" in sql
    assert "artifact.orphan_resolved" in sql


def test_artifact_orphan_sources_are_explicitly_generalized() -> None:
    sql = ARTIFACT_RETENTION_SOURCES_MIGRATION.read_text(encoding="utf-8")

    assert "'partial_publication'" in sql
    assert "'abandoned_staging'" in sql
    assert "'label_batch', 'run', 'dataset_version'" in sql
    assert "source_resource_id ~ '^lbl_" in sql
    assert "source_resource_id ~ '^run_" in sql
    assert "source_resource_id ~ '^dsv_" in sql
