"""Dependency boundary for the optional heavyweight candidate worker."""

from nunmai_adapters.autogluon_candidate import (
    AutoGluonTabularTrainer,
    CandidateTrainer,
)


def get_candidate_trainer() -> CandidateTrainer:
    return AutoGluonTabularTrainer()
