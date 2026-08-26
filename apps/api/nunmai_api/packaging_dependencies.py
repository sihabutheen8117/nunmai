"""Environment-selected BentoML packaging dependency."""

from functools import lru_cache

from nunmai_adapters.bentoml_package import BentoMLCliPackager, ModelPackager


@lru_cache(maxsize=1)
def get_model_packager() -> ModelPackager:
    return BentoMLCliPackager()
