"""Source adapter protocol and normalized failure boundary."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol, runtime_checkable

from nunmai_contracts.source_snapshot import (
    ConnectionTestResult,
    DiscoveryResult,
    SnapshotManifest,
    SnapshotPlan,
    SourceDefinition,
    SourceKind,
)


class AdapterErrorCode(StrEnum):
    INVALID_CONFIGURATION = "invalid_configuration"
    AUTHENTICATION_FAILED = "authentication_failed"
    AUTHORIZATION_FAILED = "authorization_failed"
    NOT_FOUND = "not_found"
    RATE_LIMITED = "rate_limited"
    SOURCE_UNAVAILABLE = "source_unavailable"
    UNSUPPORTED = "unsupported"
    INTERNAL = "internal"


@dataclass(frozen=True, slots=True)
class AdapterError(Exception):
    """Safe, engine-neutral error suitable for control-plane persistence."""

    code: AdapterErrorCode
    safe_message: str
    retryable: bool

    def __str__(self) -> str:
        return self.safe_message


@runtime_checkable
class SourceAdapter(Protocol):
    """Contract implemented by file, PostgreSQL, and future dlt adapters.

    Implementations receive credential references, never serialized plaintext
    secrets. They must normalize native results and exceptions at this boundary.
    """

    @property
    def name(self) -> str: ...

    @property
    def version(self) -> str: ...

    @property
    def source_kind(self) -> SourceKind: ...

    def test_connection(self, source: SourceDefinition) -> ConnectionTestResult: ...

    def discover(self, source: SourceDefinition) -> DiscoveryResult: ...

    def create_snapshot(
        self,
        source: SourceDefinition,
        plan: SnapshotPlan,
    ) -> SnapshotManifest: ...


def validate_snapshot_result(
    source: SourceDefinition,
    plan: SnapshotPlan,
    manifest: SnapshotManifest,
) -> SnapshotManifest:
    """Reject a normalized manifest that does not fulfill its approved plan."""

    shared_fields = (
        "organization_id",
        "project_id",
        "dataset_version_id",
        "run_id",
        "request_fingerprint",
        "manifest_uri",
    )
    if any(getattr(plan, field) != getattr(manifest, field) for field in shared_fields):
        raise AdapterError(
            AdapterErrorCode.INTERNAL,
            "Adapter result does not match the approved snapshot plan.",
            retryable=False,
        )
    if source.source_id != plan.source_id or source.source_id != manifest.source_id:
        raise AdapterError(
            AdapterErrorCode.INTERNAL,
            "Adapter result does not match the approved source.",
            retryable=False,
        )
    if source.kind != plan.source_kind:
        raise AdapterError(
            AdapterErrorCode.INTERNAL,
            "Adapter source kind does not match the approved snapshot plan.",
            retryable=False,
        )

    planned_assets = {asset.asset_id: asset for asset in plan.assets}
    manifested_assets = {asset.asset_id: asset for asset in manifest.assets}
    if planned_assets.keys() != manifested_assets.keys():
        raise AdapterError(
            AdapterErrorCode.INTERNAL,
            "Adapter result has an unexpected snapshot asset set.",
            retryable=False,
        )
    for asset_id, planned in planned_assets.items():
        manifested = manifested_assets[asset_id]
        if planned.locator != manifested.locator:
            raise AdapterError(
                AdapterErrorCode.INTERNAL,
                "Adapter result has an unexpected asset locator.",
                retryable=False,
            )
        if any(
            not artifact.uri.startswith(planned.output_prefix)
            for artifact in manifested.artifacts
        ):
            raise AdapterError(
                AdapterErrorCode.INTERNAL,
                "Adapter result wrote outside its approved asset prefix.",
                retryable=False,
            )
    return manifest
