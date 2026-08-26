from pathlib import Path

import pytest
from pydantic import ValidationError

from nunmai_benchmarks.churn import (
    canonical_csv,
    detect_drift,
    detect_leakage,
    generate_partition,
    load_definition,
    partition_fingerprint,
    reference_score,
    run_churn_acceptance,
)
from nunmai_contracts.benchmark import BenchmarkDefinition


DEFINITION_PATH = Path("benchmarks/churn_v1/benchmark.json")


def definition() -> BenchmarkDefinition:
    return load_definition(DEFINITION_PATH)


def partition(name: str):
    return next(item for item in definition().partitions if item.name == name)


def test_checked_in_benchmark_definition_is_valid_and_complete() -> None:
    value = definition()

    assert value.task == "binary_classification"
    assert value.entity_column == "customer_id"
    assert value.as_of_column == "as_of_date"
    assert value.target_column == "churned_30d"
    assert {item.name for item in value.partitions} == {"train", "holdout", "drift"}


def test_generated_partitions_match_pinned_fingerprints() -> None:
    value = definition()

    for item in value.partitions:
        rows = generate_partition(value, item)
        assert len(rows) == item.row_count
        assert partition_fingerprint(value, rows) == item.expected_sha256
        assert canonical_csv(value, rows).endswith(b"\n")


def test_generation_is_byte_reproducible() -> None:
    value = definition()
    item = next(entry for entry in value.partitions if entry.name == "holdout")

    first = canonical_csv(value, generate_partition(value, item))
    second = canonical_csv(value, generate_partition(value, item))

    assert first == second


def test_known_post_outcome_leakage_traps_are_all_detected() -> None:
    value = definition()

    assert detect_leakage(value) == sorted(value.expected_leakage_columns)


def test_leakage_columns_cannot_be_declared_safe_or_at_prediction() -> None:
    payload = definition().model_dump(mode="json")
    payload["safe_feature_columns"].append("cancellation_date")
    with pytest.raises(ValidationError, match="safe features"):
        BenchmarkDefinition.model_validate(payload)

    payload = definition().model_dump(mode="json")
    leakage = next(column for column in payload["columns"] if column["role"] == "leakage_trap")
    leakage["availability"] = "at_prediction"
    with pytest.raises(ValidationError, match="post-outcome"):
        BenchmarkDefinition.model_validate(payload)


def test_reference_score_does_not_use_post_outcome_values() -> None:
    value = definition()
    row = generate_partition(value, partition("holdout"))[0]
    changed = dict(row)
    changed.update(
        {
            "cancellation_date": "2099-12-31",
            "account_status_after_30d": "tampered",
            "refund_after_churn": 999,
        }
    )

    assert reference_score(row) == reference_score(changed)


def test_synthetic_drift_variant_triggers_expected_signals() -> None:
    value = definition()
    holdout = generate_partition(value, partition("holdout"))
    drift = generate_partition(value, partition("drift"))
    detected = detect_drift(holdout, drift)

    assert set(value.expected_drift_columns).issubset(detected)


def test_full_acceptance_report_passes_all_gates() -> None:
    report = run_churn_acceptance(definition())

    assert report.passed is True
    assert report.failures == []
    assert report.replay_fingerprints_match is True
    assert report.temporal_split_valid is True
    assert report.leakage_recall == 1.0
    assert report.reference_auc >= 0.65
    assert report.reference_auc - report.random_baseline_auc >= 0.15
    assert report.scoring_ms_per_1000_rows <= 100


def test_generator_change_fails_the_pinned_fingerprint_gate() -> None:
    payload = definition().model_dump(mode="json")
    payload["seed"] += 1
    report = run_churn_acceptance(BenchmarkDefinition.model_validate(payload))

    assert report.passed is False
    assert "partition_fingerprint_mismatch" in report.failures


def test_train_and_holdout_contain_both_target_classes() -> None:
    value = definition()
    for name in ("train", "holdout"):
        rows = generate_partition(value, partition(name))
        assert {int(row[value.target_column]) for row in rows} == {0, 1}
