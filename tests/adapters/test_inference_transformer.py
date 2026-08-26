import json
from pathlib import Path

import numpy as np
import pytest

from nunmai_adapters.inference_transformer import (
    InferenceTransformError,
    build_parity_probe_rows,
    transform_rows,
    transformer_input_columns,
)
from tests.domain.test_baseline import baseline_inputs


def test_frozen_training_transformer_compiles_for_raw_inference_rows(
    tmp_path: Path,
) -> None:
    store, _, _, prepared, _ = baseline_inputs(tmp_path)
    transformer = json.loads(store.read_bytes(prepared.transformer.uri))
    rows = build_parity_probe_rows(transformer)

    features = transform_rows(transformer, rows, prepared.feature_columns)

    assert features.shape == (3, len(prepared.feature_columns))
    assert np.all(np.isfinite(features))
    assert transformer_input_columns(transformer) == [
        item["source_column"] for item in transformer["features"]
    ]
    assert len(set(prepared.feature_columns)) == features.shape[1]


def test_inference_transformer_rejects_missing_extra_and_invalid_values() -> None:
    transformer = {
        "schema_version": "1.0.0",
        "plan_id": "pln_test",
        "plan_sha256": "a" * 64,
        "training_partition_only_fit": True,
        "features": [
            {
                "source_column": "amount",
                "logical_type": "number",
                "transformation": "numeric",
                "imputation": {"strategy": "median", "value": 2.5},
                "output_columns": ["prepared_feature_0000"],
            },
            {
                "source_column": "segment",
                "logical_type": "string",
                "transformation": "one_hot",
                "imputation": {"strategy": "none", "value": None},
                "categories": ["a", "b"],
                "handle_unknown": "all_zero",
                "output_columns": [
                    "prepared_feature_0001__category_0000",
                    "prepared_feature_0001__category_0001",
                ],
            },
        ],
    }
    outputs = [
        "prepared_feature_0000",
        "prepared_feature_0001__category_0000",
        "prepared_feature_0001__category_0001",
    ]
    transformed = transform_rows(
        transformer,
        [{"amount": None, "segment": "unknown"}],
        outputs,
    )
    assert transformed.tolist() == [[2.5, 0.0, 0.0]]

    with pytest.raises(InferenceTransformError, match="exactly match"):
        transform_rows(transformer, [{"amount": 1.0}], outputs)
    with pytest.raises(InferenceTransformError, match="numeric"):
        transform_rows(
            transformer,
            [{"amount": True, "segment": "a"}],
            outputs,
        )
