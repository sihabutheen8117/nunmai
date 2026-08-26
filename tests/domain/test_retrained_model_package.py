from datetime import timedelta
from io import BytesIO
import hashlib
import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from pydantic import ValidationError

from nunmai_api.model_package_service import BentoMLModelPackageService, ModelPackagingError
from nunmai_api.retrained_model_package_service import (
    RetrainedBentoMLModelPackageService,
)
from nunmai_api.retraining_acceptance_service import RetrainingAcceptanceService
from nunmai_contracts.governance import (
    ActorRole,
    ApprovalDecision,
    ModelVersionState,
    contract_fingerprint,
)
from nunmai_contracts.identifiers import idempotent_id
from nunmai_contracts.retraining_acceptance import (
    RetrainedChallengerNominationRequest,
    create_retrained_candidate_acceptance_transition,
)
from nunmai_contracts.retraining_execution import (
    RetrainingCandidateComparisonManifest,
    RetrainingComparisonArtifact,
    RetrainingExecutionAuthorization,
    retraining_comparison_artifact_prefix,
)
from nunmai_contracts.retraining_review import (
    RetrainingCandidateComparisonRequirements,
)
from tests.domain.test_model_package import (
    FakeModelPackager,
    accepted_package_inputs,
)
from tests.domain.test_retraining_acceptance import (
    OPS,
    REVIEWER,
    T0,
    passing_comparison,
)


def _json_bytes(value: object) -> bytes:
    return (
        json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")


def retrained_package_inputs(tmp_path: Path):
    store, _, prepared, original_candidate, original_transition = (
        accepted_package_inputs(tmp_path)
    )
    incumbent = BentoMLModelPackageService(
        store,
        FakeModelPackager(),
        clock=lambda: original_transition.transitioned_at + timedelta(seconds=1),
    ).execute(
        candidate=original_candidate,
        acceptance_transition=original_transition,
        prepared=prepared,
        current_model_state=ModelVersionState.ACCEPTED,
    )
    template = passing_comparison()
    requirements = RetrainingCandidateComparisonRequirements.model_validate(
        {
            **template.requirements.model_dump(mode="json"),
            "organization_id": prepared.organization_id,
            "project_id": prepared.project_id,
            "plan_id": prepared.plan_id,
            "incumbent_deployment_id": incumbent.deployment_id,
            "incumbent_model_version_id": incumbent.model_version_id,
        }
    )
    authorization = RetrainingExecutionAuthorization.model_validate(
        {
            **template.authorization.model_dump(mode="json"),
            "organization_id": prepared.organization_id,
            "project_id": prepared.project_id,
            "comparison_requirements_sha256": contract_fingerprint(requirements),
            "plan_id": prepared.plan_id,
            "preparation_run_id": prepared.preparation_run_id,
            "prepared_manifest_sha256": contract_fingerprint(prepared),
            "incumbent_deployment_id": incumbent.deployment_id,
            "incumbent_model_version_id": incumbent.model_version_id,
            "incumbent_package_sha256": contract_fingerprint(incumbent),
        }
    )
    prefix = retraining_comparison_artifact_prefix(
        prepared.organization_id,
        prepared.project_id,
        template.proposal_id,
        template.comparison_id,
    )
    model_bundle = b"exact-accepted-retrained-model-bundle"
    shared_sink = BytesIO()
    pq.write_table(
        pa.table(
            {
                "prediction_id": [f"pred-{index}" for index in range(10)],
                "incumbent_probability": [0.4] * 10,
                "challenger_probability": [0.8] * 10,
                "observed_label": [0, 1] * 5,
            }
        ),
        shared_sink,
        compression="zstd",
    )
    model_stored = store.put_immutable(f"{prefix}challenger-model.zip", model_bundle)
    shared_stored = store.put_immutable(
        f"{prefix}shared-window.parquet",
        shared_sink.getvalue(),
    )
    comparison = RetrainingCandidateComparisonManifest.model_validate(
        {
            **template.model_dump(mode="json"),
            "organization_id": prepared.organization_id,
            "project_id": prepared.project_id,
            "authorization": authorization.model_dump(mode="json"),
            "authorization_sha256": contract_fingerprint(authorization),
            "requirements": requirements.model_dump(mode="json"),
            "requirements_sha256": contract_fingerprint(requirements),
            "plan_id": prepared.plan_id,
            "preparation_run_id": prepared.preparation_run_id,
            "prepared_manifest_sha256": contract_fingerprint(prepared),
            "incumbent_deployment_id": incumbent.deployment_id,
            "incumbent_model_version_id": incumbent.model_version_id,
            "incumbent_package_sha256": contract_fingerprint(incumbent),
            "challenger_model_artifact": RetrainingComparisonArtifact(
                uri=model_stored.uri,
                media_type="application/zip",
                byte_size=model_stored.byte_size,
                sha256=model_stored.sha256,
            ).model_dump(mode="json"),
            "shared_window_artifact": RetrainingComparisonArtifact(
                uri=shared_stored.uri,
                media_type="application/vnd.apache.parquet",
                byte_size=shared_stored.byte_size,
                sha256=shared_stored.sha256,
            ).model_dump(mode="json"),
            "manifest_uri": f"{prefix}manifest.json",
        }
    )
    store.put_immutable(
        comparison.manifest_uri,
        _json_bytes(comparison.model_dump(mode="json")),
    )
    candidate = RetrainingAcceptanceService(
        clock=lambda: T0 + timedelta(minutes=3)
    ).nominate(
        comparison=comparison,
        request=RetrainedChallengerNominationRequest(
            actor_roles=[ActorRole.OPERATIONS_APPROVER],
            rationale="Nominate the passing challenger for independent ML review.",
        ),
        requested_by=OPS,
        requested_at=T0 + timedelta(minutes=3),
        correlation_id="corr-retrained-package",
        idempotency_key="retrained-candidate:package-0001",
    )
    decision = ApprovalDecision(
        decision_id=idempotent_id(
            "apd", candidate.approval_request.approval_id, REVIEWER
        ),
        approval_id=candidate.approval_request.approval_id,
        organization_id=candidate.organization_id,
        project_id=candidate.project_id,
        decision="approve",
        decided_by=REVIEWER,
        actor_roles=[ActorRole.ML_REVIEWER],
        decided_at=T0 + timedelta(minutes=4),
        rationale="The exact retrained challenger is accepted for package validation.",
        request_fingerprint=candidate.approval_request_sha256,
        correlation_id="corr-retrained-package-acceptance",
    )
    transition = create_retrained_candidate_acceptance_transition(
        transition_id=idempotent_id(
            "mst", candidate.model_version_id, candidate.approval_request.approval_id
        ),
        candidate=candidate,
        decisions=[decision],
        triggering_decision=decision,
    )
    return store, prepared, incumbent, candidate, transition, model_bundle


def test_accepted_retrained_challenger_builds_an_exact_non_promoting_package(
    tmp_path: Path,
) -> None:
    store, prepared, incumbent, candidate, transition, model_bundle = (
        retrained_package_inputs(tmp_path)
    )
    packager = FakeModelPackager()
    service = RetrainedBentoMLModelPackageService(
        store,
        packager,
        clock=lambda: transition.transitioned_at + timedelta(seconds=1),
    )

    first = service.execute(
        candidate=candidate,
        acceptance_transition=transition,
        incumbent_package=incumbent,
        prepared=prepared,
        current_model_state=ModelVersionState.ACCEPTED,
    )
    replayed = service.execute(
        candidate=candidate,
        acceptance_transition=transition,
        incumbent_package=incumbent,
        prepared=prepared,
        current_model_state=ModelVersionState.ACCEPTED,
        retained=first,
    )

    assert replayed == first
    assert packager.calls == 1
    assert store.read_bytes(first.source_model_clone.uri) == model_bundle
    assert first.source_model_clone.sha256 == candidate.model_artifact.sha256
    assert first.source_model_sha256 == hashlib.sha256(model_bundle).hexdigest()
    assert first.parity.passed is True
    assert first.state == "package_validated"
    assert first.promotion_authorized is False
    assert first.champion_alias_changed is False
    assert first.production_traffic_authorized is False

    tampered = first.model_dump(mode="python")
    tampered["champion_alias_changed"] = True
    with pytest.raises(ValidationError):
        type(first).model_validate(tampered)


def test_retrained_packaging_fails_closed_before_acceptance_and_on_drift(
    tmp_path: Path,
) -> None:
    store, prepared, incumbent, candidate, transition, _ = retrained_package_inputs(
        tmp_path
    )
    packager = FakeModelPackager()
    service = RetrainedBentoMLModelPackageService(store, packager)
    with pytest.raises(
        ModelPackagingError,
        match="retrained_candidate_model_is_not_accepted",
    ):
        service.execute(
            candidate=candidate,
            acceptance_transition=transition,
            incumbent_package=incumbent,
            prepared=prepared,
            current_model_state=ModelVersionState.CANDIDATE,
        )
    assert packager.calls == 0

    divergent = RetrainedBentoMLModelPackageService(
        store,
        FakeModelPackager(probability_delta=0.01),
    )
    with pytest.raises(
        ModelPackagingError,
        match="retrained_package_training_serving_parity_failed",
    ):
        divergent.execute(
            candidate=candidate,
            acceptance_transition=transition,
            incumbent_package=incumbent,
            prepared=prepared,
            current_model_state=ModelVersionState.ACCEPTED,
        )
