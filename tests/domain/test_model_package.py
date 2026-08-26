from datetime import timedelta
import hashlib
from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError

from nunmai_adapters.bentoml_package import PackageBuildResult
from nunmai_api.baseline_service import LogisticBaselineService
from nunmai_api.candidate_service import AutoGluonCandidateService
from nunmai_api.model_package_service import (
    BentoMLModelPackageService,
    ModelPackagingError,
)
from nunmai_contracts.candidate_acceptance import create_candidate_acceptance_transition
from nunmai_contracts.governance import ApprovalDecisionKind, ModelVersionState
from tests.domain.test_baseline import baseline_inputs
from tests.domain.test_candidate import FakeCandidateTrainer
from tests.domain.test_candidate_acceptance import reviewer_decision


class FakeModelPackager:
    packager_name = "bentoml"

    def __init__(self, probability_delta: float = 0.0) -> None:
        self.calls = 0
        self.probability_delta = probability_delta

    def build_and_verify(self, **kwargs) -> PackageBuildResult:
        self.calls += 1
        features = kwargs["parity_features"]
        source = np.where(features[:, 0] >= np.median(features[:, 0]), 0.9, 0.1)
        packaged = np.clip(source + self.probability_delta, 0, 1)
        digest = "sha256:" + "a" * 64
        return PackageBuildResult(
            packager_version="1.4.39-test",
            bento_tag="nunmai_test:package1",
            service_source_sha256="b" * 64,
            preprocessor_source_sha256="d" * 64,
            dependency_lock_sha256="c" * 64,
            package_bundle=b"deterministic-bento-bundle",
            image_reference=f"registry.local/nunmai/test:package1@{digest}",
            image_digest=digest,
            source_probabilities=source,
            packaged_probabilities=packaged,
            packaged_features=np.asarray(kwargs["parity_features"], dtype=np.float64),
            packaged_model_sha256=hashlib.sha256(kwargs["model_bundle"]).hexdigest(),
            packaged_signature_sha256=hashlib.sha256(
                kwargs["signature_json"]
            ).hexdigest(),
            packaged_transformer_sha256=hashlib.sha256(
                kwargs["transformer_json"]
            ).hexdigest(),
        )


def accepted_package_inputs(tmp_path: Path):
    store, proposal, review, prepared, decided_at = baseline_inputs(tmp_path)
    baseline = LogisticBaselineService(
        store,
        clock=lambda: decided_at + timedelta(seconds=2),
    ).execute(
        review=review,
        prepared=prepared,
        authorized_at=decided_at,
    )
    candidate = AutoGluonCandidateService(
        store,
        FakeCandidateTrainer(),
        clock=lambda: decided_at + timedelta(seconds=3),
    ).execute(
        review=review,
        prepared=prepared,
        baseline=baseline,
        authorized_at=decided_at,
        correlation_id="corr-model-package",
    )
    decision = reviewer_decision(candidate, ApprovalDecisionKind.APPROVE)
    transition = create_candidate_acceptance_transition(
        transition_id="mst_99999999-9999-4999-8999-999999999999",
        candidate=candidate,
        decisions=[decision],
        triggering_decision=decision,
    )
    return store, proposal, prepared, candidate, transition


def test_only_accepted_candidate_builds_immutable_parity_checked_package(
    tmp_path: Path,
) -> None:
    store, proposal, prepared, candidate, transition = accepted_package_inputs(tmp_path)
    packager = FakeModelPackager()
    service = BentoMLModelPackageService(
        store,
        packager,
        clock=lambda: transition.transitioned_at + timedelta(seconds=1),
    )

    first = service.execute(
        candidate=candidate,
        acceptance_transition=transition,
        prepared=prepared,
        current_model_state=ModelVersionState.ACCEPTED,
    )
    repeated = service.execute(
        candidate=candidate,
        acceptance_transition=transition,
        prepared=prepared,
        current_model_state=ModelVersionState.ACCEPTED,
        retained=first,
    )

    assert repeated == first
    assert packager.calls == 1
    assert first.state == "package_validated"
    assert first.production_traffic_authorized is False
    assert first.parity.passed is True
    assert first.parity.maximum_absolute_probability_delta == 0
    assert first.image.image_reference.endswith(f"@{first.image.image_digest}")
    assert first.candidate == candidate
    assert first.acceptance_transition == transition
    assert store.read_bytes(first.package_artifact.uri) == b"deterministic-bento-bundle"

    tampered = first.model_dump(mode="python")
    tampered["production_traffic_authorized"] = True
    with pytest.raises(ValidationError):
        type(first).model_validate(tampered)


def test_pending_candidate_and_prediction_drift_fail_closed(tmp_path: Path) -> None:
    store, proposal, prepared, candidate, transition = accepted_package_inputs(tmp_path)
    packager = FakeModelPackager()
    service = BentoMLModelPackageService(store, packager)

    with pytest.raises(ModelPackagingError, match="candidate_model_is_not_accepted"):
        service.execute(
            candidate=candidate,
            acceptance_transition=transition,
            prepared=prepared,
            current_model_state=ModelVersionState.CANDIDATE,
        )
    assert packager.calls == 0

    divergent = BentoMLModelPackageService(store, FakeModelPackager(0.01))
    with pytest.raises(
        ModelPackagingError,
        match="package_training_serving_parity_failed",
    ):
        divergent.execute(
            candidate=candidate,
            acceptance_transition=transition,
            prepared=prepared,
            current_model_state=ModelVersionState.ACCEPTED,
        )
    assert not any(
        "deployments" in path.parts
        for path in store.root.rglob("*")
    )
