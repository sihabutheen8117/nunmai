"""Run one bounded tenant/project artifact-orphan sweep."""

from __future__ import annotations

import argparse
import json
import os

from nunmai_api.artifact_dependencies import get_artifact_store
from nunmai_api.artifact_retention_service import ArtifactOrphanSweeper
from nunmai_api.repository import get_repository


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--organization-id", required=True)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--correlation-id", required=True)
    parser.add_argument("--limit", type=int, default=100)
    return parser.parse_args()


def main() -> None:
    if not os.getenv("NUNMAI_DATABASE_URL", "").strip():
        raise SystemExit("NUNMAI_DATABASE_URL is required for durable orphan sweeping")
    arguments = _arguments()
    report = ArtifactOrphanSweeper(
        get_repository(),
        get_artifact_store(),
    ).sweep(
        organization_id=arguments.organization_id,
        project_id=arguments.project_id,
        correlation_id=arguments.correlation_id,
        limit=arguments.limit,
    )
    print(json.dumps(report.model_dump(mode="json"), sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
