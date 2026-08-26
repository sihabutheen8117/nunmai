import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from nunmai_contracts.pipeline_plan import PipelinePlan

ROOT = Path(__file__).resolve().parents[2]


def load_example(name: str) -> dict:
    path = ROOT / "contracts" / "examples" / name
    return json.loads(path.read_text(encoding="utf-8"))


def test_valid_pipeline_plan_round_trips() -> None:
    plan = PipelinePlan.model_validate(load_example("pipeline-plan.valid.json"))

    assert plan.schema_version == "1.0.0"
    assert plan.objective.target == "churned"
    assert plan.deployment.modes == ["batch", "online"]
    assert plan.model_validate_json(plan.model_dump_json()) == plan


def test_invalid_pipeline_plan_rejects_leakage_and_unknown_operator() -> None:
    with pytest.raises(ValidationError) as exc_info:
        PipelinePlan.model_validate(load_example("pipeline-plan.invalid.json"))

    errors = exc_info.value.errors()
    assert any("target cannot also be an entity key" in error["msg"] for error in errors)
    assert any("execute_python" in str(error["input"]) for error in errors)


def test_generated_schema_forbids_extra_fields() -> None:
    schema = PipelinePlan.model_json_schema()

    assert schema["additionalProperties"] is False
    assert "objective" in schema["properties"]

