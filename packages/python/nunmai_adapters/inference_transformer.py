"""Pure inference compiler for the frozen approved tabular transformer."""

from datetime import UTC, date, datetime
import json
import math

import numpy as np


class InferenceTransformError(ValueError):
    pass


def _stable_key(value: object) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )


def _completed_value(value: object, feature: dict[str, object]) -> object:
    imputation = feature.get("imputation")
    if not isinstance(imputation, dict):
        raise InferenceTransformError("transformer imputation is invalid")
    strategy = imputation.get("strategy")
    if value is None:
        if strategy == "none" or imputation.get("value") is None:
            raise InferenceTransformError("required raw feature is null")
        return imputation["value"]
    return value


def _temporal_value(value: object, logical_type: str) -> float:
    try:
        if logical_type == "date":
            parsed = value if isinstance(value, date) else date.fromisoformat(str(value))
            if isinstance(parsed, datetime):
                parsed = parsed.date()
            return float((parsed - date(1970, 1, 1)).days * 86_400_000_000)
        parsed_datetime = (
            value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
        )
        if parsed_datetime.tzinfo is None:
            delta = parsed_datetime - datetime(1970, 1, 1)
            return float(int(delta.total_seconds() * 1_000_000))
        return float(int(parsed_datetime.astimezone(UTC).timestamp() * 1_000_000))
    except (TypeError, ValueError, OverflowError) as exc:
        raise InferenceTransformError("raw temporal feature is invalid") from exc


def transformer_input_columns(transformer: dict[str, object]) -> list[str]:
    if transformer.get("schema_version") != "1.0.0" or transformer.get(
        "training_partition_only_fit"
    ) is not True:
        raise InferenceTransformError("unsupported transformer contract")
    features = transformer.get("features")
    if not isinstance(features, list) or not features:
        raise InferenceTransformError("transformer features are missing")
    columns: list[str] = []
    for feature in features:
        if not isinstance(feature, dict):
            raise InferenceTransformError("transformer feature is invalid")
        source = feature.get("source_column")
        if not isinstance(source, str) or not source:
            raise InferenceTransformError("transformer source column is invalid")
        columns.append(source)
    if len(set(columns)) != len(columns):
        raise InferenceTransformError("transformer source columns must be unique")
    return columns


def transform_rows(
    transformer: dict[str, object],
    rows: list[dict[str, object]],
    expected_output_columns: list[str],
) -> np.ndarray:
    input_columns = transformer_input_columns(transformer)
    if not rows:
        raise InferenceTransformError("at least one inference row is required")
    expected_inputs = set(input_columns)
    if any(set(row) != expected_inputs for row in rows):
        raise InferenceTransformError("raw rows must exactly match transformer inputs")
    features = transformer["features"]
    assert isinstance(features, list)
    output_names: list[str] = []
    output_values: list[list[float]] = [[] for _ in rows]
    for feature in features:
        assert isinstance(feature, dict)
        source = feature["source_column"]
        logical_type = feature.get("logical_type")
        transformation = feature.get("transformation")
        outputs = feature.get("output_columns")
        if (
            logical_type
            not in {"integer", "number", "string", "boolean", "date", "datetime"}
            or transformation not in {"numeric", "one_hot", "ordinal"}
            or not isinstance(outputs, list)
            or not outputs
            or any(not isinstance(name, str) or not name for name in outputs)
        ):
            raise InferenceTransformError("unsupported transformer feature")
        output_names.extend(outputs)
        for index, row in enumerate(rows):
            value = _completed_value(row[source], feature)
            if transformation == "numeric":
                if isinstance(value, bool):
                    raise InferenceTransformError("raw numeric feature is invalid")
                try:
                    numeric = float(value)
                except (TypeError, ValueError) as exc:
                    raise InferenceTransformError("raw numeric feature is invalid") from exc
                if not math.isfinite(numeric) or len(outputs) != 1:
                    raise InferenceTransformError("raw numeric feature is invalid")
                output_values[index].append(numeric)
            elif transformation == "one_hot":
                categories = feature.get("categories")
                if (
                    logical_type != "string"
                    or not isinstance(categories, list)
                    or len(categories) != len(outputs)
                ):
                    raise InferenceTransformError("one-hot transformer is invalid")
                key = _stable_key(value)
                output_values[index].extend(
                    1.0 if key == _stable_key(category) else 0.0
                    for category in categories
                )
            elif logical_type == "boolean":
                if not isinstance(value, bool) or len(outputs) != 1:
                    raise InferenceTransformError("raw boolean feature is invalid")
                output_values[index].append(1.0 if value else 0.0)
            elif logical_type in {"date", "datetime"} and len(outputs) == 1:
                output_values[index].append(_temporal_value(value, logical_type))
            else:
                raise InferenceTransformError("ordinal transformer is invalid")
    if output_names != expected_output_columns:
        raise InferenceTransformError("transformer outputs do not match model signature")
    array = np.asarray(output_values, dtype=np.float64)
    if (
        array.shape != (len(rows), len(expected_output_columns))
        or not np.all(np.isfinite(array))
    ):
        raise InferenceTransformError("transformed feature matrix is invalid")
    return array


def build_parity_probe_rows(transformer: dict[str, object]) -> list[dict[str, object]]:
    """Create bounded synthetic probes; no tenant row values are retained."""

    input_columns = transformer_input_columns(transformer)
    features = transformer["features"]
    assert isinstance(features, list)
    rows = [{}, {}, {}]
    for source, feature in zip(input_columns, features, strict=True):
        assert isinstance(feature, dict)
        logical_type = feature["logical_type"]
        imputation = feature["imputation"]
        assert isinstance(imputation, dict)
        has_imputation = imputation.get("strategy") != "none"
        if logical_type in {"integer", "number"}:
            values: list[object] = [0.0, 1.25, -2.5]
        elif logical_type == "string":
            categories = feature.get("categories")
            if not isinstance(categories, list) or not categories:
                raise InferenceTransformError("one-hot categories are missing")
            values = [categories[0], categories[-1], "__nunmai_unknown_category__"]
        elif logical_type == "boolean":
            values = [False, True, False]
        elif logical_type == "date":
            values = ["1970-01-01", "2000-02-29", "2030-12-31"]
        elif logical_type == "datetime":
            values = [
                "1970-01-01T00:00:00",
                "2000-02-29T12:30:00+00:00",
                "2030-12-31T23:59:59+00:00",
            ]
        else:
            raise InferenceTransformError("unsupported parity probe feature")
        if has_imputation:
            values[0] = None
        for row, value in zip(rows, values, strict=True):
            row[source] = value
    return rows
