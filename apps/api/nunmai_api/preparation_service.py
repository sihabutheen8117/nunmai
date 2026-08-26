"""Deterministic, approval-gated preparation of immutable tabular partitions."""

from collections import Counter, defaultdict
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
import hashlib
import json
import math

import pyarrow as pa
import pyarrow.parquet as parquet

from nunmai_adapters.artifacts import (
    ArtifactConflictError,
    ArtifactStore,
    ArtifactStoreError,
)
from nunmai_contracts.identifiers import idempotent_id
from nunmai_contracts.pipeline_plan import OperatorKind, PipelinePlan, SplitStrategy
from nunmai_contracts.prediction_design import (
    PredictionDesignReview,
    authorize_prediction_design_execution,
)
from nunmai_contracts.prepared_dataset import (
    PreparedArtifact,
    PreparedDatasetManifest,
    PreparedFeatureLineage,
    PreparedPartition,
    PreparedPartitionKind,
    QualityCheckResult,
    prepared_artifact_prefix,
)
from nunmai_contracts.profile import SnapshotProfileResult
from nunmai_contracts.source_snapshot import LogicalType, contract_fingerprint


SERVICE_ACTOR_ID = "svc_00000000-0000-4000-8000-000000000002"
MAX_ENCODED_FEATURES = 2_000
MAX_CATEGORIES_PER_FEATURE = 500


def _utc_now() -> datetime:
    return datetime.now(UTC)


class PreparationError(ValueError):
    def __init__(self, blockers: list[str]) -> None:
        self.blockers = sorted(set(blockers))
        super().__init__("; ".join(self.blockers))


def _json_bytes(value: object) -> bytes:
    return (
        json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")


def _json_scalar(value: object) -> str | int | float | bool | None:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise PreparationError(["non_finite_feature_value"])
        return value
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise PreparationError(["unsupported_scalar_value"])


def _stable_key(value: object) -> str:
    return json.dumps(
        _json_scalar(value),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )


def _most_frequent(values: list[object]) -> object:
    keyed: dict[str, object] = {}
    counts: Counter[str] = Counter()
    for value in values:
        if value is not None:
            key = _stable_key(value)
            keyed[key] = value
            counts[key] += 1
    if not counts:
        raise PreparationError(["training_feature_all_null"])
    key = min(counts, key=lambda item: (-counts[item], item))
    return keyed[key]


def _temporal_value(value: object) -> int:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return int((value - datetime(1970, 1, 1)).total_seconds() * 1_000_000)
        return int(value.astimezone(UTC).timestamp() * 1_000_000)
    if isinstance(value, date):
        return (value - date(1970, 1, 1)).days * 86_400_000_000
    raise PreparationError(["as_of_column_is_not_temporal"])


def _allocation(size: int, fraction: float) -> int:
    return max(1, round(size * fraction))


def _stratified_split(
    targets: list[object],
    plan: PipelinePlan,
) -> tuple[dict[PreparedPartitionKind, list[int]], list[int]]:
    classes: dict[str, list[int]] = defaultdict(list)
    for index, value in enumerate(targets):
        classes[_stable_key(value)].append(index)
    output = {kind: [] for kind in PreparedPartitionKind}
    for indices in classes.values():
        if len(indices) < 3:
            raise PreparationError(["insufficient_class_rows_for_three_way_split"])
        ordered = sorted(
            indices,
            key=lambda index: hashlib.sha256(
                f"{plan.split.random_seed}:{index}".encode("ascii")
            ).digest(),
        )
        test_count = _allocation(len(ordered), plan.split.test_fraction)
        validation_count = _allocation(len(ordered), plan.split.validation_fraction)
        if test_count + validation_count >= len(ordered):
            raise PreparationError(["insufficient_class_rows_for_three_way_split"])
        output[PreparedPartitionKind.TEST].extend(ordered[:test_count])
        output[PreparedPartitionKind.VALIDATION].extend(
            ordered[test_count : test_count + validation_count]
        )
        output[PreparedPartitionKind.TRAIN].extend(
            ordered[test_count + validation_count :]
        )
    for kind in PreparedPartitionKind:
        output[kind].sort(
            key=lambda index: hashlib.sha256(
                f"{plan.split.random_seed}:{kind}:{index}".encode("ascii")
            ).digest()
        )
    return output, []


def _time_split(
    table: pa.Table,
    plan: PipelinePlan,
) -> tuple[dict[PreparedPartitionKind, list[int]], list[int]]:
    as_of = plan.objective.as_of_column
    if as_of is None:
        raise PreparationError(["time_split_requires_as_of_column"])
    times = table.column(as_of).to_pylist()
    if any(value is None for value in times):
        raise PreparationError([f"as_of_column_has_nulls:{as_of}"])
    temporal = [_temporal_value(value) for value in times]
    entity_values = [table.column(name).to_pylist() for name in plan.objective.entity_keys]
    groups: dict[str, list[int]] = defaultdict(list)
    for index in range(table.num_rows):
        key = json.dumps(
            [_json_scalar(values[index]) for values in entity_values],
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
        )
        groups[key].append(index)
    ordered_groups = sorted(
        groups.items(),
        key=lambda item: (max(temporal[index] for index in item[1]), item[0]),
    )

    def take_tail(candidates: list[tuple[str, list[int]]], desired: int):
        selected: list[tuple[str, list[int]]] = []
        count = 0
        while candidates and count < desired:
            group = candidates.pop()
            selected.append(group)
            count += len(group[1])
        selected.reverse()
        return selected

    remaining = list(ordered_groups)
    test_groups = take_tail(
        remaining,
        _allocation(table.num_rows, plan.split.test_fraction),
    )
    validation_groups = take_tail(
        remaining,
        _allocation(table.num_rows, plan.split.validation_fraction),
    )
    train_groups = remaining
    if not train_groups or not validation_groups or not test_groups:
        raise PreparationError(["insufficient_groups_for_time_split"])

    excluded: list[int] = []
    embargo = plan.split.leakage_embargo_days * 86_400_000_000
    test_start = min(temporal[index] for _, group in test_groups for index in group)
    kept_validation = []
    for group in validation_groups:
        if max(temporal[index] for index in group[1]) >= test_start - embargo:
            excluded.extend(group[1])
        else:
            kept_validation.append(group)
    validation_groups = kept_validation
    if not validation_groups:
        raise PreparationError(["embargo_removed_validation_partition"])
    validation_start = min(
        temporal[index] for _, group in validation_groups for index in group
    )
    kept_train = []
    for group in train_groups:
        if max(temporal[index] for index in group[1]) >= validation_start - embargo:
            excluded.extend(group[1])
        else:
            kept_train.append(group)
    train_groups = kept_train
    if not train_groups:
        raise PreparationError(["embargo_removed_training_partition"])

    output: dict[PreparedPartitionKind, list[int]] = {}
    for kind, selected in (
        (PreparedPartitionKind.TRAIN, train_groups),
        (PreparedPartitionKind.VALIDATION, validation_groups),
        (PreparedPartitionKind.TEST, test_groups),
    ):
        output[kind] = sorted(
            [index for _, group in selected for index in group],
            key=lambda index: (temporal[index], index),
        )
    return output, sorted(excluded)


def _read_exact_snapshot(
    store: ArtifactStore,
    evidence: SnapshotProfileResult,
    plan: PipelinePlan,
) -> pa.Table:
    snapshot = evidence.snapshot
    if set(plan.snapshot.selected_assets) != {item.asset_id for item in snapshot.assets}:
        raise PreparationError(["plan_assets_do_not_match_snapshot"])
    tables: list[pa.Table] = []
    for asset in snapshot.assets:
        for artifact in asset.artifacts:
            try:
                content = store.read_bytes(artifact.uri)
            except ArtifactStoreError as exc:
                raise PreparationError(["snapshot_artifact_missing"]) from exc
            if (
                len(content) != artifact.byte_size
                or hashlib.sha256(content).hexdigest() != artifact.sha256
            ):
                raise PreparationError(["snapshot_artifact_fingerprint_mismatch"])
            try:
                tables.append(parquet.read_table(pa.BufferReader(content)))
            except (pa.ArrowInvalid, pa.ArrowNotImplementedError) as exc:
                raise PreparationError(["snapshot_parquet_is_invalid"]) from exc
    if not tables:
        raise PreparationError(["snapshot_has_no_artifacts"])
    try:
        table = pa.concat_tables(tables) if len(tables) > 1 else tables[0]
    except pa.ArrowInvalid as exc:
        raise PreparationError(["snapshot_asset_schemas_do_not_match"]) from exc
    if table.num_rows != snapshot.total_row_count:
        raise PreparationError(["snapshot_row_count_mismatch"])
    return table.combine_chunks().replace_schema_metadata(None)


def _validate_plan_operators(
    plan: PipelinePlan,
    logical_types: dict[str, LogicalType],
    null_counts: dict[str, int],
) -> None:
    blockers: list[str] = []
    feature_names = [feature.name for feature in plan.features]
    operations: dict[str, list[tuple[OperatorKind, object]]] = defaultdict(list)
    for step in plan.preparation:
        if (
            len(step.inputs) != 1
            or step.inputs != step.outputs
            or step.inputs[0] not in feature_names
            or step.kind not in {OperatorKind.IMPUTE, OperatorKind.ENCODE}
            or not step.reversible
            or step.expected_row_impact != "none"
        ):
            blockers.append(f"unsupported_preparation_operator:{step.step_id}")
            continue
        operations[step.inputs[0]].append((step.kind, step.parameters.get("strategy")))
    for feature in plan.features:
        if feature.source_columns != [feature.name] or not feature.point_in_time_safe:
            blockers.append(f"unsupported_feature_lineage:{feature.name}")
        kind = logical_types[feature.name]
        expected: list[tuple[OperatorKind, object]] = []
        if null_counts[feature.name]:
            expected.append(
                (
                    OperatorKind.IMPUTE,
                    "median"
                    if kind in {LogicalType.INTEGER, LogicalType.NUMBER}
                    else "most_frequent",
                )
            )
        if kind == LogicalType.STRING:
            expected.append((OperatorKind.ENCODE, "one_hot"))
        elif kind in {LogicalType.BOOLEAN, LogicalType.DATE, LogicalType.DATETIME}:
            expected.append((OperatorKind.ENCODE, "ordinal"))
        if operations[feature.name] != expected:
            blockers.append(f"preparation_steps_do_not_match_plan:{feature.name}")
    expected_quality = {
        "target_not_null": {"max_null_fraction": 0.0},
        "target_binary_cardinality": {"expected_distinct_count": 2},
        "entity_keys_not_null": {"max_null_fraction": 0.0},
    }
    blockers.extend(
        f"unsupported_quality_expectation:{item.expectation}"
        for item in plan.quality
        if (
            item.expectation not in expected_quality
            or item.severity != "error"
            or item.failure_behavior != "block"
            or item.parameters != expected_quality.get(item.expectation)
        )
    )
    if {item.expectation for item in plan.quality} != set(expected_quality):
        blockers.append("required_quality_expectations_missing")
    if blockers:
        raise PreparationError(blockers)


def _prepare_features(
    table: pa.Table,
    plan: PipelinePlan,
    train_indices: list[int],
    logical_types: dict[str, LogicalType],
    null_counts: dict[str, int],
) -> tuple[dict[str, list[float]], list[PreparedFeatureLineage], list[dict[str, object]]]:
    output: dict[str, list[float]] = {}
    lineage: list[PreparedFeatureLineage] = []
    transforms: list[dict[str, object]] = []
    reserved = {
        *plan.objective.entity_keys,
        plan.objective.target,
        *([plan.objective.as_of_column] if plan.objective.as_of_column else []),
    }
    for feature_index, feature in enumerate(plan.features):
        source = feature.name
        values = table.column(source).to_pylist()
        training = [values[index] for index in train_indices]
        logical_type = logical_types[source]
        base = f"prepared_feature_{feature_index:04d}"
        if base in reserved:
            raise PreparationError([f"prepared_feature_name_collision:{base}"])

        if logical_type in {LogicalType.INTEGER, LogicalType.NUMBER}:
            numeric = [float(value) for value in training if value is not None]
            if not numeric:
                raise PreparationError([f"training_feature_all_null:{source}"])
            if any(not math.isfinite(value) for value in numeric):
                raise PreparationError([f"non_finite_feature_value:{source}"])
            ordered = sorted(numeric)
            middle = len(ordered) // 2
            median = (
                ordered[middle]
                if len(ordered) % 2
                else (ordered[middle - 1] + ordered[middle]) / 2
            )
            transformed = [median if value is None else float(value) for value in values]
            if any(not math.isfinite(value) for value in transformed):
                raise PreparationError([f"non_finite_feature_value:{source}"])
            output[base] = transformed
            lineage.append(
                PreparedFeatureLineage(
                    source_column=source,
                    output_columns=[base],
                    transformation="numeric",
                )
            )
            transforms.append(
                {
                    "source_column": source,
                    "logical_type": logical_type,
                    "transformation": "numeric",
                    "imputation": {
                        "strategy": "median" if null_counts[source] else "none",
                        "value": median if null_counts[source] else None,
                    },
                    "output_columns": [base],
                }
            )
            continue

        fill = _most_frequent(training) if any(value is None for value in values) else None
        completed = [fill if value is None else value for value in values]
        if logical_type == LogicalType.STRING:
            categories_by_key = {
                _stable_key(value): value for value in (completed[index] for index in train_indices)
            }
            category_keys = sorted(categories_by_key)
            if len(category_keys) > MAX_CATEGORIES_PER_FEATURE:
                raise PreparationError([f"feature_cardinality_exceeds_limit:{source}"])
            names = [f"{base}__category_{index:04d}" for index in range(len(category_keys))]
            for category_key, name in zip(category_keys, names, strict=True):
                output[name] = [
                    1.0 if _stable_key(value) == category_key else 0.0
                    for value in completed
                ]
            lineage.append(
                PreparedFeatureLineage(
                    source_column=source,
                    output_columns=names,
                    transformation="one_hot",
                )
            )
            transforms.append(
                {
                    "source_column": source,
                    "logical_type": logical_type,
                    "transformation": "one_hot",
                    "imputation": {
                        "strategy": "most_frequent" if fill is not None else "none",
                        "value": _json_scalar(fill),
                    },
                    "categories": [_json_scalar(categories_by_key[key]) for key in category_keys],
                    "handle_unknown": "all_zero",
                    "output_columns": names,
                }
            )
        elif logical_type in {LogicalType.BOOLEAN, LogicalType.DATE, LogicalType.DATETIME}:
            transformed = (
                [1.0 if value else 0.0 for value in completed]
                if logical_type == LogicalType.BOOLEAN
                else [float(_temporal_value(value)) for value in completed]
            )
            output[base] = transformed
            lineage.append(
                PreparedFeatureLineage(
                    source_column=source,
                    output_columns=[base],
                    transformation="ordinal",
                )
            )
            transforms.append(
                {
                    "source_column": source,
                    "logical_type": logical_type,
                    "transformation": "ordinal",
                    "imputation": {
                        "strategy": "most_frequent" if fill is not None else "none",
                        "value": _json_scalar(fill),
                    },
                    "output_columns": [base],
                }
            )
        else:
            raise PreparationError([f"unsupported_feature_type:{source}"])
        if len(output) > MAX_ENCODED_FEATURES:
            raise PreparationError(["encoded_feature_count_exceeds_limit"])
    return output, lineage, transforms


def _parquet_bytes(table: pa.Table) -> bytes:
    sink = pa.BufferOutputStream()
    parquet.write_table(
        table.replace_schema_metadata(None),
        sink,
        compression="zstd",
        use_dictionary=False,
        write_statistics=True,
        version="2.6",
        data_page_version="1.0",
    )
    return sink.getvalue().to_pybytes()


def validate_prepared_artifacts(
    artifact_store: ArtifactStore,
    manifest: PreparedDatasetManifest,
) -> None:
    """Verify every artifact referenced by a prepared manifest before reuse."""

    for artifact in [manifest.transformer, *manifest.partitions]:
        try:
            content = artifact_store.read_bytes(artifact.uri)
        except ArtifactStoreError as exc:
            raise PreparationError(["prepared_artifact_missing"]) from exc
        if (
            len(content) != artifact.byte_size
            or hashlib.sha256(content).hexdigest() != artifact.sha256
        ):
            raise PreparationError(["prepared_artifact_fingerprint_mismatch"])


class PreparedDatasetService:
    version = "approved-tabular-preparation-v1"

    def __init__(
        self,
        artifact_store: ArtifactStore,
        *,
        clock: Callable[[], datetime] = _utc_now,
        created_by: str = SERVICE_ACTOR_ID,
        code_image_digest: str | None = None,
    ) -> None:
        self.artifact_store = artifact_store
        self.clock = clock
        self.created_by = created_by
        runtime = f"{self.version}|pyarrow:{pa.__version__}"
        self.code_image_digest = code_image_digest or (
            "sha256:" + hashlib.sha256(runtime.encode("utf-8")).hexdigest()
        )

    def execute(
        self,
        *,
        review: PredictionDesignReview,
        evidence: SnapshotProfileResult,
        authorized_at: datetime,
        idempotency_key: str,
    ) -> PreparedDatasetManifest:
        plan = authorize_prediction_design_execution(review, authorized_at)
        proposal = review.proposal
        if not 16 <= len(idempotency_key) <= 200 or any(
            character not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._:-"
            for character in idempotency_key
        ):
            raise PreparationError(["invalid_idempotency_key"])
        if (
            evidence.snapshot.organization_id != plan.organization_id
            or evidence.snapshot.project_id != plan.project_id
            or evidence.snapshot.dataset_version_id != plan.snapshot.dataset_version_id
            or evidence.profile.profile_id != proposal.profile_id
            or contract_fingerprint(evidence.snapshot)
            != evidence.profile.snapshot_manifest_sha256
            or contract_fingerprint(evidence.profile) != proposal.profile_sha256
        ):
            raise PreparationError(["preparation_evidence_does_not_match_plan"])

        run_id = idempotent_id(
            "run",
            plan.organization_id,
            plan.project_id,
            plan.plan_id,
            self.version,
            idempotency_key,
        )
        prefix = prepared_artifact_prefix(
            plan.organization_id,
            plan.project_id,
            plan.plan_id,
            run_id,
        )
        manifest_uri = f"{prefix}manifest.json"
        if self.artifact_store.exists(manifest_uri):
            existing = PreparedDatasetManifest.model_validate_json(
                self.artifact_store.read_bytes(manifest_uri)
            )
            if (
                existing.preparation_run_id != run_id
                or existing.organization_id != plan.organization_id
                or existing.project_id != plan.project_id
                or existing.plan_id != plan.plan_id
                or existing.dataset_version_id != plan.snapshot.dataset_version_id
                or existing.profile_id != proposal.profile_id
                or existing.approval_id != proposal.approval_request.approval_id
                or existing.plan_sha256 != proposal.plan_sha256
                or existing.snapshot_manifest_sha256
                != evidence.profile.snapshot_manifest_sha256
                or existing.approval_request_sha256
                != proposal.approval_request_sha256
            ):
                raise PreparationError(["existing_preparation_evidence_mismatch"])
            validate_prepared_artifacts(self.artifact_store, existing)
            return existing

        table = _read_exact_snapshot(self.artifact_store, evidence, plan)
        column_names = set(table.column_names)
        required = {
            plan.objective.target,
            *plan.objective.entity_keys,
            *(feature.name for feature in plan.features),
        }
        if plan.objective.as_of_column:
            required.add(plan.objective.as_of_column)
        missing = sorted(required.difference(column_names))
        if missing:
            raise PreparationError([f"prepared_column_missing:{name}" for name in missing])

        target_values = table.column(plan.objective.target).to_pylist()
        blockers: list[str] = []
        if any(value is None for value in target_values):
            blockers.append(f"target_has_nulls:{plan.objective.target}")
        distinct_targets = {_stable_key(value) for value in target_values if value is not None}
        if len(distinct_targets) != 2:
            blockers.append(f"target_is_not_binary:{plan.objective.target}")
        positive_key = _stable_key(plan.objective.positive_class)
        if positive_key not in distinct_targets:
            blockers.append(f"positive_class_not_present:{plan.objective.target}")
        for entity in plan.objective.entity_keys:
            if table.column(entity).null_count:
                blockers.append(f"entity_key_has_nulls:{entity}")
        if blockers:
            raise PreparationError(blockers)

        logical_types = {column.name: column.logical_type for column in evidence.profile.columns}
        null_counts = {column.name: column.null_count for column in evidence.profile.columns}
        missing_profile_columns = sorted(required.difference(logical_types))
        if missing_profile_columns:
            raise PreparationError(
                [f"profile_column_missing:{name}" for name in missing_profile_columns]
            )
        _validate_plan_operators(plan, logical_types, null_counts)
        if plan.split.strategy == SplitStrategy.STRATIFIED:
            split, excluded = _stratified_split(target_values, plan)
        elif plan.split.strategy == SplitStrategy.TIME:
            split, excluded = _time_split(table, plan)
        else:
            raise PreparationError([f"unsupported_split_strategy:{plan.split.strategy}"])

        for kind, indices in split.items():
            keys = {_stable_key(target_values[index]) for index in indices}
            if keys != distinct_targets:
                blockers.append(f"partition_missing_target_class:{kind}")
        if blockers:
            raise PreparationError(blockers)

        feature_values, lineage, learned_transforms = _prepare_features(
            table,
            plan,
            split[PreparedPartitionKind.TRAIN],
            logical_types,
            null_counts,
        )
        metadata_columns = [
            *plan.objective.entity_keys,
            *([plan.objective.as_of_column] if plan.objective.as_of_column else []),
            plan.objective.target,
        ]
        output_data: dict[str, object] = {
            name: table.column(name) for name in metadata_columns
        }
        output_data.update(feature_values)
        prepared = pa.table(output_data).replace_schema_metadata(None)

        transformer_payload = {
            "schema_version": "1.0.0",
            "plan_id": plan.plan_id,
            "plan_sha256": proposal.plan_sha256,
            "training_partition_only_fit": True,
            "features": learned_transforms,
        }
        transformer_stored = self.artifact_store.put_immutable(
            f"{prefix}transformer.json",
            _json_bytes(transformer_payload),
        )
        transformer = PreparedArtifact(
            uri=transformer_stored.uri,
            media_type="application/json",
            byte_size=transformer_stored.byte_size,
            sha256=transformer_stored.sha256,
        )

        partitions: list[PreparedPartition] = []
        for kind in PreparedPartitionKind:
            indices = split[kind]
            partition_table = prepared.take(pa.array(indices, type=pa.int64()))
            content = _parquet_bytes(partition_table)
            stored = self.artifact_store.put_immutable(
                f"{prefix}partitions/{kind}.parquet",
                content,
            )
            positive_count = sum(
                _stable_key(target_values[index]) == positive_key for index in indices
            )
            partitions.append(
                PreparedPartition(
                    kind=kind,
                    uri=stored.uri,
                    media_type="application/vnd.apache.parquet",
                    byte_size=stored.byte_size,
                    sha256=stored.sha256,
                    row_count=len(indices),
                    positive_count=positive_count,
                    negative_count=len(indices) - positive_count,
                )
            )

        created_at = max(self.clock(), authorized_at)
        decision_ids = [item.decision_id for item in review.decisions]
        decision_sha256s = [contract_fingerprint(item) for item in review.decisions]
        quality = [
            QualityCheckResult(
                expectation="target_not_null",
                columns=[plan.objective.target],
                observed={"null_count": 0},
            ),
            QualityCheckResult(
                expectation="target_binary_cardinality",
                columns=[plan.objective.target],
                observed={"distinct_count": 2},
            ),
            QualityCheckResult(
                expectation="positive_class_present",
                columns=[plan.objective.target],
                observed={
                    "positive_count": sum(item.positive_count for item in partitions)
                },
            ),
            QualityCheckResult(
                expectation="entity_keys_not_null",
                columns=plan.objective.entity_keys,
                observed={"null_count": 0},
            ),
            QualityCheckResult(
                expectation="partition_class_coverage",
                columns=[plan.objective.target],
                observed={"partition_count": 3},
            ),
        ]
        manifest = PreparedDatasetManifest(
            preparation_run_id=run_id,
            organization_id=plan.organization_id,
            project_id=plan.project_id,
            plan_id=plan.plan_id,
            dataset_version_id=plan.snapshot.dataset_version_id,
            profile_id=proposal.profile_id,
            approval_id=proposal.approval_request.approval_id,
            plan_sha256=proposal.plan_sha256,
            snapshot_manifest_sha256=evidence.profile.snapshot_manifest_sha256,
            profile_sha256=proposal.profile_sha256,
            approval_request_sha256=proposal.approval_request_sha256,
            approval_decision_ids=decision_ids,
            approval_decision_sha256s=decision_sha256s,
            source_row_count=table.num_rows,
            excluded_row_count=len(excluded),
            output_row_count=sum(len(indices) for indices in split.values()),
            target_column=plan.objective.target,
            entity_columns=plan.objective.entity_keys,
            as_of_column=plan.objective.as_of_column,
            feature_columns=[name for item in lineage for name in item.output_columns],
            feature_lineage=lineage,
            quality_checks=quality,
            transformer=transformer,
            partitions=partitions,
            manifest_uri=manifest_uri,
            code_image_digest=self.code_image_digest,
            authorized_at=authorized_at,
            created_at=created_at,
            created_by=self.created_by,
        )
        try:
            self.artifact_store.put_immutable(manifest_uri, _json_bytes(manifest.model_dump(mode="json")))
        except ArtifactConflictError:
            existing = PreparedDatasetManifest.model_validate_json(
                self.artifact_store.read_bytes(manifest_uri)
            )
            if (
                existing.preparation_run_id != run_id
                or existing.plan_id != plan.plan_id
                or existing.plan_sha256 != proposal.plan_sha256
                or existing.snapshot_manifest_sha256
                != evidence.profile.snapshot_manifest_sha256
                or existing.approval_request_sha256
                != proposal.approval_request_sha256
            ):
                raise PreparationError(["existing_preparation_evidence_mismatch"])
            validate_prepared_artifacts(self.artifact_store, existing)
            return existing
        return manifest
