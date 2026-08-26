"""Version 1 deployment-topology contract and security invariants."""

from enum import StrEnum
import re
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

DIGEST_IMAGE = re.compile(r"^[a-z0-9._/-]+@sha256:[0-9a-f]{64}$")


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class EnvironmentKind(StrEnum):
    LOCAL = "local"
    STAGING = "staging"
    PRODUCTION = "production"


class RuntimeKind(StrEnum):
    DOCKER_COMPOSE = "docker_compose"
    KUBERNETES = "kubernetes"


class DeploymentModel(StrEnum):
    DEVELOPER_WORKSTATION = "developer_workstation"
    HOSTED_KUBERNETES = "hosted_kubernetes"
    CUSTOMER_MANAGED_KUBERNETES = "customer_managed_kubernetes"


class ServiceName(StrEnum):
    WEB = "web"
    API = "api"
    WORKER = "worker"
    SERVING = "serving"
    POSTGRESQL = "postgresql"
    OBJECT_STORAGE = "object_storage"
    ORCHESTRATOR = "orchestrator"
    MODEL_TRACKING = "model_tracking"
    IDENTITY = "identity"
    POLICY = "policy"
    SECRETS = "secrets"
    TELEMETRY = "telemetry"


class ServiceMode(StrEnum):
    WORKLOAD = "workload"
    HOST_PROCESS = "host_process"
    MANAGED_EXTERNAL = "managed_external"


class Exposure(StrEnum):
    PUBLIC_INGRESS = "public_ingress"
    CLUSTER_INTERNAL = "cluster_internal"
    HOST_LOOPBACK = "host_loopback"
    NONE = "none"


class ServiceTopology(StrictModel):
    name: ServiceName
    enabled: bool
    mode: ServiceMode
    exposure: Exposure
    replicas: int = Field(ge=0, le=100)
    image: str | None = Field(default=None, min_length=1, max_length=500)
    service_account: str | None = Field(default=None, min_length=1, max_length=120)
    handles_tenant_data: bool

    @model_validator(mode="after")
    def validate_service(self) -> Self:
        if self.enabled and self.mode == ServiceMode.WORKLOAD and self.image is None:
            raise ValueError("enabled workloads require an image")
        if self.mode in {ServiceMode.MANAGED_EXTERNAL, ServiceMode.HOST_PROCESS}:
            if self.image is not None:
                raise ValueError("managed/host services cannot define an image")
        if self.enabled and self.replicas == 0:
            raise ValueError("enabled services require at least one replica")
        if not self.enabled and self.replicas != 0:
            raise ValueError("disabled services must have zero replicas")
        return self


class SecurityTopology(StrictModel):
    identity_provider: Literal["development_headers", "keycloak_oidc"]
    authorization_provider: Literal["development_checks", "opa"]
    secret_provider: Literal["local_environment", "openbao"]
    development_tenant_header_enabled: bool
    tls_required: bool
    default_deny_network_policy: bool
    postgres_rls_forced: bool
    workload_identity_required: bool
    image_digests_required: bool
    signed_images_required: bool
    unrestricted_egress_allowed: bool


class DataProtectionTopology(StrictModel):
    region: str | None = Field(default=None, min_length=2, max_length=80)
    residency_policy_reference: str | None = Field(default=None, min_length=1, max_length=200)
    encrypted_in_transit: bool
    encrypted_at_rest: bool
    backups_enabled: bool
    restore_test_evidence_reference: str | None = Field(
        default=None, min_length=1, max_length=200
    )


class NetworkFlow(StrictModel):
    source: ServiceName
    destination: ServiceName
    ports: list[int] = Field(min_length=1, max_length=10)
    purpose: str = Field(min_length=3, max_length=200)

    @model_validator(mode="after")
    def validate_flow(self) -> Self:
        if self.source == self.destination:
            raise ValueError("network flows must connect different services")
        if any(port < 1 or port > 65535 for port in self.ports):
            raise ValueError("network flow ports must be valid TCP ports")
        if len(set(self.ports)) != len(self.ports):
            raise ValueError("network flow ports must be unique")
        return self


class ExternalEgressRule(StrictModel):
    source: ServiceName
    destination_class: Literal[
        "customer_source",
        "identity_provider",
        "notification_provider",
        "llm_provider",
    ]
    enabled: bool
    approval_required: bool
    purpose: str = Field(min_length=3, max_length=200)


class ReleaseTopology(StrictModel):
    release_eligible: bool
    open_decisions: list[str] = Field(default_factory=list, max_length=30)


class EnvironmentTopology(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    environment: EnvironmentKind
    deployment_model: DeploymentModel
    runtime: RuntimeKind
    namespace: str = Field(min_length=1, max_length=80)
    security: SecurityTopology
    data_protection: DataProtectionTopology
    services: list[ServiceTopology] = Field(min_length=1)
    network_flows: list[NetworkFlow] = Field(default_factory=list)
    external_egress: list[ExternalEgressRule] = Field(default_factory=list)
    release: ReleaseTopology

    @model_validator(mode="after")
    def validate_topology(self) -> Self:
        services = {service.name: service for service in self.services}
        if len(services) != len(self.services):
            raise ValueError("service names must be unique")
        required = {
            ServiceName.WEB,
            ServiceName.API,
            ServiceName.WORKER,
            ServiceName.SERVING,
            ServiceName.POSTGRESQL,
            ServiceName.OBJECT_STORAGE,
            ServiceName.ORCHESTRATOR,
            ServiceName.MODEL_TRACKING,
            ServiceName.IDENTITY,
            ServiceName.POLICY,
            ServiceName.SECRETS,
            ServiceName.TELEMETRY,
        }
        if set(services) != required:
            raise ValueError("topology must declare every standard service boundary")

        public_allowed = {ServiceName.WEB, ServiceName.API, ServiceName.SERVING}
        for service in self.services:
            if service.exposure == Exposure.PUBLIC_INGRESS and service.name not in public_allowed:
                raise ValueError("data/platform services cannot have public ingress")
        for flow in self.network_flows:
            if (
                flow.source not in services
                or flow.destination not in services
                or not services[flow.source].enabled
                or not services[flow.destination].enabled
            ):
                raise ValueError("network flows may reference only enabled declared services")
        flow_keys = [
            (flow.source, flow.destination, tuple(flow.ports))
            for flow in self.network_flows
        ]
        if len(set(flow_keys)) != len(flow_keys):
            raise ValueError("network flows must be unique")
        if any(not services[rule.source].enabled for rule in self.external_egress):
            raise ValueError("egress rules may reference only enabled services")

        if self.environment == EnvironmentKind.LOCAL:
            self._validate_local()
        else:
            self._validate_cluster(services)
        if self.environment == EnvironmentKind.PRODUCTION:
            self._validate_production_release(services)
        return self

    def _validate_local(self) -> None:
        if self.runtime != RuntimeKind.DOCKER_COMPOSE:
            raise ValueError("local topology must use Docker Compose")
        if self.deployment_model != DeploymentModel.DEVELOPER_WORKSTATION:
            raise ValueError("local topology must be a developer workstation")
        if not self.security.development_tenant_header_enabled:
            raise ValueError("local topology must explicitly declare its development header")
        if self.security.identity_provider != "development_headers":
            raise ValueError("local topology must use development identity headers")
        if self.security.secret_provider != "local_environment":
            raise ValueError("local topology must use the local environment secret provider")
        if self.release.release_eligible:
            raise ValueError("local topology cannot be release eligible")
        if any(
            service.exposure == Exposure.PUBLIC_INGRESS for service in self.services
        ):
            raise ValueError("local services must bind to loopback or remain internal")

    def _validate_cluster(self, services: dict[ServiceName, ServiceTopology]) -> None:
        if self.runtime != RuntimeKind.KUBERNETES:
            raise ValueError("staging and production topologies must use Kubernetes")
        security = self.security
        if security.development_tenant_header_enabled:
            raise ValueError("cluster topologies cannot enable development tenant headers")
        if security.identity_provider != "keycloak_oidc":
            raise ValueError("cluster topologies require OIDC identity")
        if security.authorization_provider != "opa":
            raise ValueError("cluster topologies require OPA authorization")
        if security.secret_provider != "openbao":
            raise ValueError("cluster topologies require external secret references")
        required_true = (
            security.tls_required,
            security.default_deny_network_policy,
            security.postgres_rls_forced,
            security.workload_identity_required,
            security.image_digests_required,
        )
        if not all(required_true) or security.unrestricted_egress_allowed:
            raise ValueError("cluster security controls are incomplete")
        for service in services.values():
            if service.exposure == Exposure.HOST_LOOPBACK:
                raise ValueError("cluster services cannot use host-loopback exposure")
            if service.mode == ServiceMode.HOST_PROCESS:
                raise ValueError("cluster services cannot use host-process mode")
            if service.enabled and service.mode == ServiceMode.WORKLOAD:
                if service.image is None or not DIGEST_IMAGE.fullmatch(service.image):
                    raise ValueError("cluster workload images must be digest pinned")
                if service.service_account is None:
                    raise ValueError("cluster workloads require a service account")

    def _validate_production_release(
        self,
        services: dict[ServiceName, ServiceTopology],
    ) -> None:
        if not self.release.release_eligible:
            if not self.release.open_decisions:
                raise ValueError("non-eligible production topology must list open decisions")
            return
        data = self.data_protection
        if self.release.open_decisions:
            raise ValueError("release-eligible production cannot have open decisions")
        if not self.security.signed_images_required:
            raise ValueError("release-eligible production requires signed images")
        if any(
            service.image is not None and ".invalid/" in service.image
            for service in services.values()
        ):
            raise ValueError("release-eligible production cannot use placeholder images")
        if any(
            rule.enabled and rule.destination_class == "llm_provider"
            for rule in self.external_egress
        ):
            raise ValueError("production LLM egress requires a later approved policy")
        if (
            data.region is None
            or data.residency_policy_reference is None
            or not data.encrypted_in_transit
            or not data.encrypted_at_rest
            or not data.backups_enabled
            or data.restore_test_evidence_reference is None
        ):
            raise ValueError("release-eligible production data protection is incomplete")
        for name in (ServiceName.WEB, ServiceName.API, ServiceName.WORKER):
            if not services[name].enabled or services[name].replicas < 2:
                raise ValueError("release-eligible production requires redundant core workloads")
