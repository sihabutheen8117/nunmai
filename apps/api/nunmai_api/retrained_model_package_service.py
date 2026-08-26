"""BentoML packaging for one independently accepted retrained challenger."""

from collections.abc import Callable
from datetime import UTC, datetime
import hashlib
import json
import os

import numpy as np

from nunmai_adapters.artifacts import ArtifactStore, ArtifactStoreError
from nunmai_adapters.bentoml_package import ModelPackager, ModelPackagingRuntimeError
from nunmai_adapters.inference_transformer import (
    InferenceTransformError,
    build_parity_probe_rows,
    transform_rows,
    transformer_input_columns,
)
from nunmai_api.baseline_service import SERVICE_ACTOR_ID
from nunmai_api.model_package_service import (
    ModelPackagingError,
    _array_sha256,
    _json_bytes,
    validate_model_package_artifacts,
)
from nunmai_api.preparation_service import validate_prepared_artifacts
from nunmai_api.retraining_execution_service import (
    validate_retraining_comparison_artifacts,
)
from nunmai_contracts.governance import ModelVersionState, contract_fingerprint
from nunmai_contracts.identifiers import idempotent_id
from nunmai_contracts.model_package import (
    BinaryClassificationSignature,
    OciImageProvenance,
    PackageArtifact,
    PackagingParityReport,
    SignatureInput,
    SignatureOutput,
    deployment_artifact_prefix,
)
from nunmai_contracts.prepared_dataset import PreparedDatasetManifest
from nunmai_contracts.retrained_model_package import RetrainedModelPackageManifest
from nunmai_contracts.retraining_acceptance import (
    RetrainedCandidateAcceptanceTransition,
    RetrainedChallengerCandidate,
)
from nunmai_contracts.retraining_execution import RetrainingComparisonArtifact


def _utc_now() -> datetime:
    return datetime.now(UTC)


def validate_retrained_model_package_artifacts(
    artifact_store: ArtifactStore,
    manifest: RetrainedModelPackageManifest,
) -> None:
    for artifact in (
        manifest.source_model_clone,
        manifest.package_artifact,
        manifest.parity_artifact,
    ):
        try:
            content = artifact_store.read_bytes(artifact.uri)
        except ArtifactStoreError as exc:
            raise ModelPackagingError(
                ["retrained_model_package_artifact_missing"]
            ) from exc
        if (
            len(content) != artifact.byte_size
            or hashlib.sha256(content).hexdigest() != artifact.sha256
        ):
            raise ModelPackagingError(
                ["retrained_model_package_artifact_fingerprint_mismatch"]
            )
    try:
        retained = RetrainedModelPackageManifest.model_validate_json(
            artifact_store.read_bytes(manifest.manifest_uri)
        )
        parity = PackagingParityReport.model_validate_json(
            artifact_store.read_bytes(manifest.parity_artifact.uri)
        )
    except (ArtifactStoreError, ValueError) as exc:
        raise ModelPackagingError(["retrained_model_package_evidence_invalid"]) from exc
    if (
        retained != manifest
        or parity != manifest.parity
        or manifest.source_model_clone.sha256 != manifest.source_model_sha256
    ):
        raise ModelPackagingError(["retrained_model_package_evidence_mismatch"])


class RetrainedBentoMLModelPackageService:
    """Build a package, but never mutate aliases or authorize production traffic."""

    version = "nunmai-retrained-bentoml-package-v1"
    parity_tolerance = 1e-12

    def __init__(
        self,
        artifact_store: ArtifactStore,
        packager: ModelPackager,
        *,
        clock: Callable[[], datetime] = _utc_now,
        created_by: str = SERVICE_ACTOR_ID,
        packager_image_digest: str | None = None,
    ) -> None:
        self.artifact_store = artifact_store
        self.packager = packager
        self.clock = clock
        self.created_by = created_by
        runtime = f"{self.version}|packager:{packager.packager_name}"
        configured_digest = os.getenv(
            "NUNMAI_BENTOML_PACKAGER_IMAGE_DIGEST",
            "",
        ).strip()
        self.packager_image_digest = (
            packager_image_digest
            or configured_digest
            or ("sha256:" + hashlib.sha256(runtime.encode("utf-8")).hexdigest())
        )

    def execute(
        self,
        *,
        candidate: RetrainedChallengerCandidate,
        acceptance_transition: RetrainedCandidateAcceptanceTransition,
        incumbent_package: object,
        prepared: PreparedDatasetManifest,
        current_model_state: ModelVersionState,
        retained: RetrainedModelPackageManifest | None = None,
    ) -> RetrainedModelPackageManifest:
        from nunmai_contracts.model_package import ModelPackageManifest

        if not isinstance(incumbent_package, ModelPackageManifest):
            raise ModelPackagingError(["retrained_package_incumbent_invalid"])
        comparison = candidate.comparison
        candidate_sha256 = contract_fingerprint(candidate)
        transition_sha256 = contract_fingerprint(acceptance_transition)
        incumbent_sha256 = contract_fingerprint(incumbent_package)
        prepared_sha256 = contract_fingerprint(prepared)
        blockers: list[str] = []
        if current_model_state != ModelVersionState.ACCEPTED:
            blockers.append("retrained_candidate_model_is_not_accepted")
        if (
            acceptance_transition.to_state != ModelVersionState.ACCEPTED
            or acceptance_transition.organization_id != candidate.organization_id
            or acceptance_transition.project_id != candidate.project_id
            or acceptance_transition.candidate_id != candidate.candidate_id
            or acceptance_transition.comparison_id != candidate.comparison_id
            or acceptance_transition.model_version_id != candidate.model_version_id
            or acceptance_transition.candidate_manifest_sha256 != candidate_sha256
            or acceptance_transition.comparison_sha256 != candidate.comparison_sha256
        ):
            blockers.append("retrained_candidate_acceptance_evidence_mismatch")
        if (
            incumbent_package.organization_id != candidate.organization_id
            or incumbent_package.project_id != candidate.project_id
            or incumbent_package.deployment_id != comparison.incumbent_deployment_id
            or incumbent_package.model_version_id
            != comparison.incumbent_model_version_id
            or incumbent_sha256 != comparison.incumbent_package_sha256
        ):
            blockers.append("retrained_package_incumbent_lineage_mismatch")
        if (
            prepared.organization_id != candidate.organization_id
            or prepared.project_id != candidate.project_id
            or prepared.plan_id != comparison.plan_id
            or prepared.preparation_run_id != comparison.preparation_run_id
            or prepared_sha256 != comparison.prepared_manifest_sha256
            or incumbent_package.prepared_manifest_sha256 != prepared_sha256
        ):
            blockers.append("retrained_package_prepared_lineage_mismatch")
        if blockers:
            raise ModelPackagingError(blockers)
        try:
            stored_comparison = type(comparison).model_validate_json(
                self.artifact_store.read_bytes(comparison.manifest_uri)
            )
            stored_prepared = PreparedDatasetManifest.model_validate_json(
                self.artifact_store.read_bytes(prepared.manifest_uri)
            )
            validate_retraining_comparison_artifacts(
                self.artifact_store,
                comparison,
            )
            validate_model_package_artifacts(
                self.artifact_store,
                incumbent_package,
            )
            validate_prepared_artifacts(self.artifact_store, prepared)
        except (ArtifactStoreError, ValueError) as exc:
            raise ModelPackagingError(
                ["retrained_package_source_artifact_invalid"]
            ) from exc
        if stored_comparison != comparison or stored_prepared != prepared:
            raise ModelPackagingError(["retrained_package_source_manifest_mismatch"])

        deployment_id = idempotent_id(
            "dep",
            candidate.model_version_id,
            self.version,
        )
        packaging_run_id = idempotent_id("run", deployment_id, "build-verify")
        prefix = deployment_artifact_prefix(
            candidate.organization_id,
            candidate.project_id,
            deployment_id,
        )
        manifest_uri = f"{prefix}manifest.json"
        if retained is not None:
            if (
                retained.deployment_id != deployment_id
                or retained.packaging_run_id != packaging_run_id
                or retained.candidate_manifest_sha256 != candidate_sha256
                or retained.acceptance_transition_sha256 != transition_sha256
                or retained.incumbent_package_sha256 != incumbent_sha256
                or retained.prepared_manifest_sha256 != prepared_sha256
                or retained.manifest_uri != manifest_uri
            ):
                raise ModelPackagingError(["retained_retrained_package_mismatch"])
            validate_retrained_model_package_artifacts(self.artifact_store, retained)
            return retained
        if self.artifact_store.exists(manifest_uri):
            try:
                existing = RetrainedModelPackageManifest.model_validate_json(
                    self.artifact_store.read_bytes(manifest_uri)
                )
            except (ArtifactStoreError, ValueError) as exc:
                raise ModelPackagingError(
                    ["existing_retrained_package_invalid"]
                ) from exc
            if (
                existing.candidate_manifest_sha256 != candidate_sha256
                or existing.acceptance_transition_sha256 != transition_sha256
                or existing.incumbent_package_sha256 != incumbent_sha256
                or existing.prepared_manifest_sha256 != prepared_sha256
            ):
                raise ModelPackagingError(["existing_retrained_package_mismatch"])
            validate_retrained_model_package_artifacts(self.artifact_store, existing)
            return existing

        signature = BinaryClassificationSignature(
            model_version_id=candidate.model_version_id,
            engine_version=comparison.engine_version,
            selected_model_name=comparison.selected_model_name,
            inputs=[SignatureInput(name=name) for name in prepared.feature_columns],
            outputs=[
                SignatureOutput(name="positive_probability", type="float64"),
                SignatureOutput(name="predicted_positive", type="boolean"),
            ],
            selected_threshold=comparison.selected_threshold,
        )
        signature_json = _json_bytes(signature.model_dump(mode="json"))
        try:
            model_bundle = self.artifact_store.read_bytes(candidate.model_artifact.uri)
            transformer_json = self.artifact_store.read_bytes(prepared.transformer.uri)
            transformer = json.loads(transformer_json)
            serving_input_columns = transformer_input_columns(transformer)
        except (ArtifactStoreError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            raise ModelPackagingError(
                ["retrained_package_source_contract_invalid"]
            ) from exc
        if (
            len(model_bundle) != candidate.model_artifact.byte_size
            or hashlib.sha256(model_bundle).hexdigest()
            != candidate.model_artifact.sha256
            or hashlib.sha256(transformer_json).hexdigest()
            != prepared.transformer.sha256
            or [item.name for item in signature.inputs] != prepared.feature_columns
        ):
            raise ModelPackagingError(
                ["retrained_package_signature_or_preprocessor_mismatch"]
            )
        try:
            parity_raw_rows = build_parity_probe_rows(transformer)
            parity_features = transform_rows(
                transformer,
                parity_raw_rows,
                prepared.feature_columns,
            )
        except InferenceTransformError as exc:
            raise ModelPackagingError(
                ["retrained_package_preprocessing_probe_invalid"]
            ) from exc
        try:
            result = self.packager.build_and_verify(
                deployment_id=deployment_id,
                model_version_id=candidate.model_version_id,
                selected_model_name=comparison.selected_model_name,
                selected_threshold=comparison.selected_threshold,
                feature_names=prepared.feature_columns,
                model_bundle=model_bundle,
                signature_json=signature_json,
                transformer_json=transformer_json,
                parity_raw_rows=parity_raw_rows,
                parity_features=parity_features,
            )
        except ModelPackagingRuntimeError as exc:
            raise ModelPackagingError([exc.code]) from exc
        source_probabilities = np.asarray(
            result.source_probabilities,
            dtype=np.float64,
        ).reshape(-1)
        packaged_probabilities = np.asarray(
            result.packaged_probabilities,
            dtype=np.float64,
        ).reshape(-1)
        packaged_features = np.asarray(result.packaged_features, dtype=np.float64)
        if (
            not result.package_bundle
            or packaged_features.shape != parity_features.shape
            or not np.all(np.isfinite(packaged_features))
            or source_probabilities.shape != (len(parity_features),)
            or packaged_probabilities.shape != (len(parity_features),)
            or not np.all(np.isfinite(source_probabilities))
            or not np.all(np.isfinite(packaged_probabilities))
            or np.any(source_probabilities < 0)
            or np.any(source_probabilities > 1)
            or np.any(packaged_probabilities < 0)
            or np.any(packaged_probabilities > 1)
        ):
            raise ModelPackagingError(["retrained_package_runtime_evidence_invalid"])
        maximum_feature_delta = float(
            np.max(np.abs(parity_features - packaged_features))
        )
        maximum_delta = float(
            np.max(np.abs(source_probabilities - packaged_probabilities))
        )
        mismatch_count = int(
            np.sum(
                (source_probabilities >= comparison.selected_threshold)
                != (packaged_probabilities >= comparison.selected_threshold)
            )
        )
        if (
            result.packaged_model_sha256 != candidate.model_artifact.sha256
            or result.packaged_signature_sha256 != hashlib.sha256(signature_json).hexdigest()
            or result.packaged_transformer_sha256 != prepared.transformer.sha256
            or maximum_feature_delta > self.parity_tolerance
            or maximum_delta > self.parity_tolerance
            or mismatch_count
        ):
            raise ModelPackagingError(
                ["retrained_package_training_serving_parity_failed"]
            )

        parity = PackagingParityReport(
            row_count=len(parity_features),
            feature_count=len(prepared.feature_columns),
            probe_inputs_sha256=hashlib.sha256(
                _json_bytes(parity_raw_rows)
            ).hexdigest(),
            source_features_sha256=_array_sha256(parity_features),
            packaged_features_sha256=_array_sha256(packaged_features),
            source_probabilities_sha256=_array_sha256(source_probabilities),
            packaged_probabilities_sha256=_array_sha256(packaged_probabilities),
            absolute_tolerance=self.parity_tolerance,
            maximum_absolute_feature_delta=maximum_feature_delta,
            maximum_absolute_probability_delta=maximum_delta,
            predicted_class_mismatch_count=0,
        )
        clone_stored = self.artifact_store.put_immutable(
            f"{prefix}source-model.zip",
            model_bundle,
        )
        package_stored = self.artifact_store.put_immutable(
            f"{prefix}model.bento",
            result.package_bundle,
        )
        parity_stored = self.artifact_store.put_immutable(
            f"{prefix}parity.json",
            _json_bytes(parity.model_dump(mode="json")),
        )
        created_at = max(self.clock(), acceptance_transition.transitioned_at)
        manifest = RetrainedModelPackageManifest(
            deployment_id=deployment_id,
            packaging_run_id=packaging_run_id,
            organization_id=candidate.organization_id,
            project_id=candidate.project_id,
            candidate_id=candidate.candidate_id,
            comparison_id=candidate.comparison_id,
            challenger_id=candidate.challenger_id,
            proposal_id=candidate.proposal_id,
            model_version_id=candidate.model_version_id,
            plan_id=comparison.plan_id,
            preparation_run_id=comparison.preparation_run_id,
            candidate=candidate,
            candidate_manifest_sha256=candidate_sha256,
            acceptance_transition=acceptance_transition,
            acceptance_transition_sha256=transition_sha256,
            incumbent_package=incumbent_package,
            incumbent_package_sha256=incumbent_sha256,
            prepared_manifest_sha256=prepared_sha256,
            transformer_sha256=prepared.transformer.sha256,
            source_model_sha256=candidate.model_artifact.sha256,
            source_model_clone=RetrainingComparisonArtifact(
                uri=clone_stored.uri,
                media_type="application/zip",
                byte_size=clone_stored.byte_size,
                sha256=clone_stored.sha256,
            ),
            source_signature_sha256=hashlib.sha256(signature_json).hexdigest(),
            signature=signature,
            feature_columns=prepared.feature_columns,
            serving_input_columns=serving_input_columns,
            packager_version=result.packager_version,
            bento_tag=result.bento_tag,
            service_source_sha256=result.service_source_sha256,
            preprocessor_source_sha256=result.preprocessor_source_sha256,
            dependency_lock_sha256=result.dependency_lock_sha256,
            package_artifact=PackageArtifact(
                uri=package_stored.uri,
                media_type="application/vnd.bentoml.bento",
                byte_size=package_stored.byte_size,
                sha256=package_stored.sha256,
            ),
            parity_artifact=PackageArtifact(
                uri=parity_stored.uri,
                media_type="application/json",
                byte_size=parity_stored.byte_size,
                sha256=parity_stored.sha256,
            ),
            parity=parity,
            image=OciImageProvenance(
                image_reference=result.image_reference,
                image_digest=result.image_digest,
                builder_version=result.packager_version,
            ),
            manifest_uri=manifest_uri,
            packager_image_digest=self.packager_image_digest,
            accepted_at=acceptance_transition.transitioned_at,
            created_at=created_at,
            created_by=self.created_by,
        )
        self.artifact_store.put_immutable(
            manifest.manifest_uri,
            _json_bytes(manifest.model_dump(mode="json")),
        )
        validate_retrained_model_package_artifacts(self.artifact_store, manifest)
        return manifest


__all__ = [
    "RetrainedBentoMLModelPackageService",
    "validate_retrained_model_package_artifacts",
]
