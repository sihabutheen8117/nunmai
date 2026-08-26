"""Validate every checked-in environment topology against the policy contract."""

from pathlib import Path

from nunmai_contracts.environment_topology import EnvironmentKind, EnvironmentTopology


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    directory = root / "infra" / "environments"
    files = sorted(directory.glob("*.json"))
    expected = {f"{environment.value}.json" for environment in EnvironmentKind}
    actual = {path.name for path in files}
    if actual != expected:
        missing = sorted(expected - actual)
        unexpected = sorted(actual - expected)
        raise SystemExit(
            f"Topology set mismatch; missing={missing}, unexpected={unexpected}"
        )
    for path in files:
        topology = EnvironmentTopology.model_validate_json(
            path.read_text(encoding="utf-8")
        )
        if path.stem != topology.environment.value:
            raise SystemExit(f"Topology filename/environment mismatch: {path.name}")
        print(f"Validated {path.name}")


if __name__ == "__main__":
    main()
