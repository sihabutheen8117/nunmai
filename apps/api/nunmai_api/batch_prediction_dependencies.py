"""Environment-selected batch-prediction runtime dependency."""

from functools import lru_cache

from nunmai_adapters.batch_prediction import (
    BatchPredictionRuntime,
    BentoMLPackageBatchRuntime,
)


@lru_cache(maxsize=1)
def get_batch_prediction_runtime() -> BatchPredictionRuntime:
    return BentoMLPackageBatchRuntime()
