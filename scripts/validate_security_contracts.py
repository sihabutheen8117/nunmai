"""Validate checked-in security examples and their expected deterministic result."""

from datetime import datetime
import json
from pathlib import Path

from nunmai_contracts.data_classification import (
    DataClassificationManifest,
    DataHandlingRequest,
    HandlingOutcome,
    evaluate_data_handling,
)


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    examples = root / "contracts" / "examples"
    manifest = DataClassificationManifest.model_validate_json(
        (examples / "data-classification.valid.json").read_text(encoding="utf-8")
    )
    request = DataHandlingRequest.model_validate_json(
        (examples / "data-handling-request.valid.json").read_text(encoding="utf-8")
    )
    evaluated_at = datetime.fromisoformat("2026-08-24T11:00:00+00:00")
    decision = evaluate_data_handling(manifest, request, evaluated_at)
    if decision.outcome != HandlingOutcome.ALLOW:
        raise SystemExit(
            "safe handling example did not evaluate to allow: "
            + json.dumps(decision.model_dump(mode="json"), sort_keys=True)
        )
    print("Validated data classification and handling policy examples")


if __name__ == "__main__":
    main()
