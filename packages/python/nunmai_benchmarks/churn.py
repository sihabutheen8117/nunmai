"""Deterministic synthetic churn benchmark and Phase 0 acceptance checks."""

from collections import Counter
from datetime import date, timedelta
import csv
import hashlib
import io
import math
from pathlib import Path
import random
from time import perf_counter

from nunmai_contracts.benchmark import (
    BenchmarkDefinition,
    BenchmarkPartition,
    BenchmarkReport,
    ColumnAvailability,
)

Row = dict[str, str | int | float]

PARTITION_START = {
    "train": date(2024, 1, 1),
    "holdout": date(2025, 2, 1),
    "drift": date(2025, 7, 1),
}


def load_definition(path: Path) -> BenchmarkDefinition:
    return BenchmarkDefinition.model_validate_json(path.read_text(encoding="utf-8"))


def generate_partition(
    definition: BenchmarkDefinition,
    partition: BenchmarkPartition,
) -> list[Row]:
    rng = random.Random(definition.seed + partition.seed_offset)
    drifted = partition.name == "drift"
    rows: list[Row] = []
    for index in range(partition.row_count):
        as_of = PARTITION_START[partition.name] + timedelta(days=index % 120)
        tenure = 1 + int(rng.random() * (34 if drifted else 72))
        monthly_spend = round(30 + rng.random() * 75 + (30 if drifted else 0), 2)
        ticket_probability = 0.34 if drifted else 0.13
        support_tickets = sum(rng.random() < ticket_probability for _ in range(6))
        late_probability = 0.28 if drifted else 0.09
        late_payments = sum(rng.random() < late_probability for _ in range(4))
        month_to_month_probability = 0.76 if drifted else 0.43
        contract_type = (
            "month_to_month"
            if rng.random() < month_to_month_probability
            else ("one_year" if rng.random() < 0.65 else "two_year")
        )
        autopay = rng.random() < (0.36 if drifted else 0.62)
        region_roll = rng.random()
        region = "north" if region_roll < 0.35 else "south" if region_roll < 0.7 else "west"

        logit = (
            -2.35
            + 0.48 * support_tickets
            + 0.62 * late_payments
            + (0.95 if contract_type == "month_to_month" else -0.25)
            + (0.35 if monthly_spend >= 90 else 0)
            - 0.018 * tenure
            - (0.45 if autopay else 0)
        )
        probability = 1 / (1 + math.exp(-logit))
        churned = int(rng.random() < probability)
        cancellation = (
            (as_of + timedelta(days=1 + int(rng.random() * definition.label_horizon_days))).isoformat()
            if churned
            else ""
        )
        rows.append(
            {
                "customer_id": f"C-{partition.name[0].upper()}-{index:07d}",
                "as_of_date": as_of.isoformat(),
                "tenure_months": tenure,
                "monthly_spend": monthly_spend,
                "support_tickets_90d": support_tickets,
                "late_payments_90d": late_payments,
                "contract_type": contract_type,
                "autopay": int(autopay),
                "region": region,
                "churned_30d": churned,
                "cancellation_date": cancellation,
                "account_status_after_30d": "closed" if churned else "active",
                "refund_after_churn": int(churned and rng.random() < 0.72),
            }
        )
    return rows


def canonical_csv(definition: BenchmarkDefinition, rows: list[Row]) -> bytes:
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(
        buffer,
        fieldnames=[column.name for column in definition.columns],
        lineterminator="\n",
    )
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8")


def partition_fingerprint(definition: BenchmarkDefinition, rows: list[Row]) -> str:
    return hashlib.sha256(canonical_csv(definition, rows)).hexdigest()


def detect_leakage(definition: BenchmarkDefinition) -> list[str]:
    name_markers = (
        "after_",
        "cancellation",
        "refund_after",
        "outcome",
        "future",
    )
    detected = {
        column.name
        for column in definition.columns
        if column.availability == ColumnAvailability.POST_OUTCOME
        or any(marker in column.name.casefold() for marker in name_markers)
    }
    return sorted(detected)


def reference_score(row: Row) -> float:
    contract = str(row["contract_type"])
    logit = (
        -2.35
        + 0.48 * int(row["support_tickets_90d"])
        + 0.62 * int(row["late_payments_90d"])
        + (0.95 if contract == "month_to_month" else -0.25)
        + (0.35 if float(row["monthly_spend"]) >= 90 else 0)
        - 0.018 * int(row["tenure_months"])
        - (0.45 if int(row["autopay"]) else 0)
    )
    return 1 / (1 + math.exp(-logit))


def roc_auc(rows: list[Row], scores: list[float], target: str) -> float:
    labelled = sorted(
        ((score, int(row[target])) for row, score in zip(rows, scores, strict=True)),
        key=lambda item: item[0],
    )
    positives = sum(label for _, label in labelled)
    negatives = len(labelled) - positives
    if positives == 0 or negatives == 0:
        raise ValueError("AUC requires both target classes")
    positive_rank_sum = 0.0
    index = 0
    while index < len(labelled):
        end = index + 1
        while end < len(labelled) and labelled[end][0] == labelled[index][0]:
            end += 1
        average_rank = ((index + 1) + end) / 2
        positive_rank_sum += average_rank * sum(label for _, label in labelled[index:end])
        index = end
    return (positive_rank_sum - positives * (positives + 1) / 2) / (
        positives * negatives
    )


def detect_drift(reference: list[Row], current: list[Row]) -> list[str]:
    detected: set[str] = set()
    numeric = ("tenure_months", "monthly_spend", "support_tickets_90d", "late_payments_90d")
    for name in numeric:
        reference_values = [float(row[name]) for row in reference]
        current_values = [float(row[name]) for row in current]
        reference_mean = sum(reference_values) / len(reference_values)
        variance = sum((value - reference_mean) ** 2 for value in reference_values) / len(reference_values)
        standard_deviation = max(math.sqrt(variance), 1e-9)
        current_mean = sum(current_values) / len(current_values)
        if abs(current_mean - reference_mean) / standard_deviation >= 0.5:
            detected.add(name)

    for name in ("contract_type", "autopay", "region"):
        reference_counts = Counter(str(row[name]) for row in reference)
        current_counts = Counter(str(row[name]) for row in current)
        values = set(reference_counts).union(current_counts)
        total_variation = 0.5 * sum(
            abs(reference_counts[value] / len(reference) - current_counts[value] / len(current))
            for value in values
        )
        if total_variation >= 0.15:
            detected.add(name)
    return sorted(detected)


def _score_digest(rows: list[Row]) -> str:
    encoded = "\n".join(f"{reference_score(row):.12f}" for row in rows).encode("ascii")
    return hashlib.sha256(encoded).hexdigest()


def run_churn_acceptance(definition: BenchmarkDefinition) -> BenchmarkReport:
    partitions = {partition.name: partition for partition in definition.partitions}
    generated = {
        name: generate_partition(definition, partition)
        for name, partition in partitions.items()
    }
    fingerprints = {
        name: partition_fingerprint(definition, rows)
        for name, rows in generated.items()
    }
    replay = {
        name: partition_fingerprint(
            definition, generate_partition(definition, partitions[name])
        )
        for name in partitions
    }
    replay_scores_match = _score_digest(generated["holdout"]) == _score_digest(
        generate_partition(definition, partitions["holdout"])
    )
    replay_matches = fingerprints == replay and replay_scores_match

    train_dates = [date.fromisoformat(str(row[definition.as_of_column])) for row in generated["train"]]
    holdout_dates = [date.fromisoformat(str(row[definition.as_of_column])) for row in generated["holdout"]]
    temporal_split_valid = max(train_dates) < min(holdout_dates)

    leakage = detect_leakage(definition)
    expected_leakage = set(definition.expected_leakage_columns)
    leakage_recall = len(expected_leakage.intersection(leakage)) / len(expected_leakage)

    holdout = generated["holdout"]
    start = perf_counter()
    scores = [reference_score(row) for row in holdout]
    elapsed_ms = (perf_counter() - start) * 1000
    scoring_ms_per_1000 = elapsed_ms * 1000 / len(holdout)
    reference_auc = roc_auc(holdout, scores, definition.target_column)
    random_baseline_auc = 0.5
    drift = detect_drift(holdout, generated["drift"])

    failures: list[str] = []
    expected_fingerprints = {
        partition.name: partition.expected_sha256 for partition in definition.partitions
    }
    if fingerprints != expected_fingerprints:
        failures.append("partition_fingerprint_mismatch")
    if not replay_matches:
        failures.append("reproducibility_failed")
    if not temporal_split_valid:
        failures.append("temporal_split_invalid")
    if leakage_recall < definition.thresholds.minimum_leakage_recall:
        failures.append("leakage_recall_below_threshold")
    if reference_auc < definition.thresholds.minimum_reference_auc:
        failures.append("reference_auc_below_threshold")
    if (
        reference_auc - random_baseline_auc
        < definition.thresholds.minimum_auc_improvement_over_random
    ):
        failures.append("reference_improvement_below_threshold")
    detected_expected_drift = set(drift).intersection(definition.expected_drift_columns)
    if len(detected_expected_drift) < definition.thresholds.minimum_detected_drift_fields:
        failures.append("drift_detection_below_threshold")
    if scoring_ms_per_1000 > definition.thresholds.maximum_scoring_ms_per_1000_rows:
        failures.append("reference_scoring_budget_exceeded")

    return BenchmarkReport(
        benchmark_id=definition.benchmark_id,
        generator_version=definition.generator_version,
        partition_fingerprints=fingerprints,
        replay_fingerprints_match=replay_matches,
        temporal_split_valid=temporal_split_valid,
        detected_leakage_columns=leakage,
        leakage_recall=leakage_recall,
        random_baseline_auc=random_baseline_auc,
        reference_auc=reference_auc,
        detected_drift_columns=drift,
        scoring_ms_per_1000_rows=scoring_ms_per_1000,
        passed=not failures,
        failures=failures,
    )
