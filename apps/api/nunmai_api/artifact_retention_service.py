"""Register and safely sweep explicitly identified immutable artifact orphans."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
import hashlib
import json

from nunmai_adapters.artifacts import (
    ArtifactDeleteOutcome,
    ArtifactStore,
    StoredArtifact,
)
from nunmai_api.baseline_service import SERVICE_ACTOR_ID
from nunmai_api.models import AuditEvent
from nunmai_api.repository import Repository
from nunmai_contracts.artifact_retention import (
    MINIMUM_ORPHAN_RETENTION,
    ArtifactOrphanCandidate,
    ArtifactOrphanReason,
    ArtifactOrphanResolution,
    ArtifactOrphanResolutionOutcome,
    ArtifactSweepReport,
)
from nunmai_contracts.governance import (
    AuditAction,
    AuditOutcome,
    ResourceType,
    audit_payload_fingerprint,
)
from nunmai_contracts.identifiers import idempotent_id
from nunmai_contracts.monitoring import DelayedLabelBatchManifest
from nunmai_contracts.source_snapshot import contract_fingerprint


POLICY_VERSION = "artifact-retention-v1"


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _audit_event(
    *,
    event_id: str,
    organization_id: str,
    actor_id: str,
    action: AuditAction,
    resource_id: str,
    evidence_sha256: str,
    occurred_at: datetime,
    correlation_id: str,
    reason_code: str,
    previous_event_id: str | None,
) -> AuditEvent:
    return AuditEvent(
        id=event_id,
        organization_id=organization_id,
        actor_id=actor_id,
        action=action,
        resource_type=ResourceType.ARTIFACT,
        resource_id=resource_id,
        resource_evidence_sha256=evidence_sha256,
        outcome=AuditOutcome.SUCCESS,
        occurred_at=occurred_at,
        correlation_id=correlation_id,
        reason_code=reason_code,
        policy_version=POLICY_VERSION,
        previous_event_id=previous_event_id,
        payload_sha256=audit_payload_fingerprint(
            event_id=event_id,
            organization_id=organization_id,
            actor_id=actor_id,
            action=action,
            resource_type=ResourceType.ARTIFACT,
            resource_id=resource_id,
            resource_evidence_sha256=evidence_sha256,
            outcome=AuditOutcome.SUCCESS,
            occurred_at=occurred_at,
            correlation_id=correlation_id,
            reason_code=reason_code,
            policy_version=POLICY_VERSION,
            previous_event_id=previous_event_id,
        ),
    )


class ArtifactRetentionService:
    """Create candidates only from exact artifacts known to have lost publication."""

    def __init__(
        self,
        artifact_store: ArtifactStore,
        *,
        clock: Callable[[], datetime] = _utc_now,
        created_by: str = SERVICE_ACTOR_ID,
    ) -> None:
        self.artifact_store = artifact_store
        self.clock = clock
        self.created_by = created_by

    def register_delayed_label_publication_race(
        self,
        *,
        repository: Repository,
        manifest: DelayedLabelBatchManifest,
        correlation_id: str,
        previous_event_id: str | None,
    ) -> tuple[ArtifactOrphanCandidate, ...]:
        label_content = self.artifact_store.read_bytes(manifest.label_artifact.uri)
        if (
            len(label_content) != manifest.label_artifact.byte_size
            or hashlib.sha256(label_content).hexdigest()
            != manifest.label_artifact.sha256
        ):
            raise ValueError("failed label publication artifact fingerprint changed")
        expected_manifest = (
            json.dumps(
                manifest.model_dump(mode="json"),
                sort_keys=True,
                separators=(",", ":"),
            )
            + "\n"
        ).encode("utf-8")
        retained_manifest = self.artifact_store.read_bytes(manifest.manifest_uri)
        if retained_manifest != expected_manifest:
            raise ValueError("failed label publication manifest fingerprint changed")
        artifacts = (
            StoredArtifact(
                uri=manifest.label_artifact.uri,
                byte_size=len(label_content),
                sha256=manifest.label_artifact.sha256,
            ),
            StoredArtifact(
                uri=manifest.manifest_uri,
                byte_size=len(retained_manifest),
                sha256=hashlib.sha256(retained_manifest).hexdigest(),
            ),
        )
        return self.register_exact_orphans(
            repository=repository,
            organization_id=manifest.organization_id,
            project_id=manifest.project_id,
            artifacts=artifacts,
            reason=ArtifactOrphanReason.DELAYED_LABEL_PUBLICATION_RACE,
            source_resource_type="label_batch",
            source_resource_id=manifest.label_batch_id,
            correlation_id=correlation_id,
            previous_event_id=previous_event_id,
        )

    def register_exact_orphans(
        self,
        *,
        repository: Repository,
        organization_id: str,
        project_id: str,
        artifacts: tuple[StoredArtifact, ...],
        reason: ArtifactOrphanReason,
        source_resource_type: str,
        source_resource_id: str,
        correlation_id: str,
        previous_event_id: str | None,
    ) -> tuple[ArtifactOrphanCandidate, ...]:
        if not artifacts or len(artifacts) > 100:
            raise ValueError("orphan registration must contain 1 to 100 artifacts")
        for artifact in artifacts:
            content = self.artifact_store.read_bytes(artifact.uri)
            if (
                len(content) != artifact.byte_size
                or hashlib.sha256(content).hexdigest() != artifact.sha256
            ):
                raise ValueError("orphan registration artifact fingerprint changed")
        discovered_at = self.clock()
        candidates = tuple(
            ArtifactOrphanCandidate(
                orphan_id=idempotent_id(
                "obj",
                organization_id,
                project_id,
                    artifact.uri,
                    artifact.sha256,
                ),
                organization_id=organization_id,
                project_id=project_id,
                artifact_uri=artifact.uri,
                artifact_sha256=artifact.sha256,
                byte_size=artifact.byte_size,
                reason=reason,
                source_resource_type=source_resource_type,
                source_resource_id=source_resource_id,
                discovered_at=discovered_at,
                delete_after=discovered_at + MINIMUM_ORPHAN_RETENTION,
                created_by=self.created_by,
            )
            for artifact in artifacts
        )
        events: list[AuditEvent] = []
        predecessor = previous_event_id
        for candidate in candidates:
            event_id = idempotent_id("aud", candidate.orphan_id, "registered")
            event = _audit_event(
                event_id=event_id,
                organization_id=candidate.organization_id,
                actor_id=self.created_by,
                action=AuditAction.ARTIFACT_ORPHAN_REGISTERED,
                resource_id=candidate.orphan_id,
                evidence_sha256=contract_fingerprint(candidate),
                occurred_at=discovered_at,
                correlation_id=correlation_id,
                reason_code=candidate.reason.value,
                previous_event_id=predecessor,
            )
            events.append(event)
            predecessor = event_id
        return repository.register_artifact_orphans(candidates, tuple(events))


class ArtifactOrphanSweeper:
    """Resolve eligible candidates from repository references, never key guesses."""

    def __init__(
        self,
        repository: Repository,
        artifact_store: ArtifactStore,
        *,
        clock: Callable[[], datetime] = _utc_now,
        created_by: str = SERVICE_ACTOR_ID,
    ) -> None:
        self.repository = repository
        self.artifact_store = artifact_store
        self.clock = clock
        self.created_by = created_by

    def sweep(
        self,
        *,
        organization_id: str,
        project_id: str,
        correlation_id: str,
        limit: int = 100,
    ) -> ArtifactSweepReport:
        evaluated_at = self.clock()
        candidates = self.repository.list_eligible_artifact_orphans(
            organization_id,
            project_id,
            delete_before=evaluated_at,
            limit=limit,
        )
        resolutions: list[ArtifactOrphanResolution] = []
        for candidate in candidates:
            if self.repository.artifact_reference_exists(candidate):
                outcome = ArtifactOrphanResolutionOutcome.RETAINED_REFERENCE
            else:
                deleted = self.artifact_store.delete_if_match(
                    candidate.artifact_uri,
                    candidate.artifact_sha256,
                )
                outcome = {
                    ArtifactDeleteOutcome.DELETED: (
                        ArtifactOrphanResolutionOutcome.DELETED
                    ),
                    ArtifactDeleteOutcome.ALREADY_MISSING: (
                        ArtifactOrphanResolutionOutcome.ALREADY_MISSING
                    ),
                    ArtifactDeleteOutcome.FINGERPRINT_MISMATCH: (
                        ArtifactOrphanResolutionOutcome.BLOCKED_FINGERPRINT_MISMATCH
                    ),
                }[deleted]
            resolution = ArtifactOrphanResolution(
                resolution_id=idempotent_id(
                    "obj", candidate.orphan_id, outcome.value
                ),
                orphan_id=candidate.orphan_id,
                organization_id=candidate.organization_id,
                project_id=candidate.project_id,
                candidate_sha256=contract_fingerprint(candidate),
                outcome=outcome,
                artifact_deleted=outcome == ArtifactOrphanResolutionOutcome.DELETED,
                resolved_at=evaluated_at,
                created_by=self.created_by,
            )
            event_id = idempotent_id("aud", resolution.resolution_id, "resolved")
            event = _audit_event(
                event_id=event_id,
                organization_id=resolution.organization_id,
                actor_id=self.created_by,
                action=AuditAction.ARTIFACT_ORPHAN_RESOLVED,
                resource_id=resolution.resolution_id,
                evidence_sha256=contract_fingerprint(resolution),
                occurred_at=evaluated_at,
                correlation_id=correlation_id,
                reason_code=resolution.outcome.value,
                previous_event_id=idempotent_id(
                    "aud", candidate.orphan_id, "registered"
                ),
            )
            resolutions.append(self.repository.resolve_artifact_orphan(resolution, event))
        return ArtifactSweepReport(
            organization_id=organization_id,
            project_id=project_id,
            evaluated_at=evaluated_at,
            candidate_count=len(resolutions),
            deleted_count=sum(
                item.outcome == ArtifactOrphanResolutionOutcome.DELETED
                for item in resolutions
            ),
            missing_count=sum(
                item.outcome == ArtifactOrphanResolutionOutcome.ALREADY_MISSING
                for item in resolutions
            ),
            retained_reference_count=sum(
                item.outcome == ArtifactOrphanResolutionOutcome.RETAINED_REFERENCE
                for item in resolutions
            ),
            fingerprint_mismatch_count=sum(
                item.outcome
                == ArtifactOrphanResolutionOutcome.BLOCKED_FINGERPRINT_MISMATCH
                for item in resolutions
            ),
            resolution_ids=[item.resolution_id for item in resolutions],
        )
