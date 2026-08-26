"""Environment-selected orchestration dependency."""

from functools import lru_cache
import os

from nunmai_adapters.orchestration import (
    BatchOrchestrator,
    DagsterGraphQLBatchOrchestrator,
    InlineBatchOrchestrator,
)


@lru_cache(maxsize=4)
def _configured_batch_orchestrator(endpoint: str) -> BatchOrchestrator:
    if not endpoint:
        return InlineBatchOrchestrator()
    return DagsterGraphQLBatchOrchestrator(endpoint)


def get_batch_orchestrator() -> BatchOrchestrator:
    return _configured_batch_orchestrator(
        os.getenv("NUNMAI_DAGSTER_GRAPHQL_URL", "").strip()
    )
