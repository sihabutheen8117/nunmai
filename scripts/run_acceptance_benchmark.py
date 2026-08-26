"""Run the checked-in churn benchmark and emit its acceptance report."""

import argparse
import json
from pathlib import Path

from nunmai_benchmarks.churn import load_definition, run_churn_acceptance


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--definition",
        type=Path,
        default=root / "benchmarks" / "churn_v1" / "benchmark.json",
    )
    arguments = parser.parse_args()
    definition = load_definition(arguments.definition)
    report = run_churn_acceptance(definition)
    print(json.dumps(report.model_dump(mode="json"), indent=2, sort_keys=True))
    if not report.passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
