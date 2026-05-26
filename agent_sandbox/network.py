"""Network allowlist, proxy, and explicit service planning helpers."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from .docker import DockerBindMount, DockerClient, DockerRunPlan, container_name, network_name


class NetworkError(RuntimeError):
    """Raised for network planning or lifecycle failures."""


InstanceKind = Literal["sandbox", "run"]
DEFAULT_PROXY_PORT = 8888
DEFAULT_PROXY_IMAGE = "tinyproxy:latest"
DEFAULT_SERVICE_IMAGE = "alpine/socat:latest"
DEFAULT_NO_PROXY = "localhost,127.0.0.1"
_TINYPROXY_TEMPLATE = Path(__file__).resolve().parent.parent / "containers" / "tinyproxy.conf.tmpl"
_CONTAINER_PROXY_CONFIG = "/etc/tinyproxy/tinyproxy.conf"
_CONTAINER_PROXY_FILTER = "/etc/tinyproxy/filter"


@dataclass(frozen=True)
class ProxyPlan:
    """Planned per-instance Tinyproxy sidecar and rendered config paths."""

    kind: InstanceKind
    identifier: str
    network: str
    container_name: str
    config_path: Path
    filter_path: Path
    port: int = DEFAULT_PROXY_PORT
    image: str = DEFAULT_PROXY_IMAGE

    @property
    def endpoint(self) -> str:
        """Return the DNS endpoint visible on the instance Docker network."""

        return self.container_name

    @property
    def url(self) -> str:
        """Return the HTTP proxy URL for main container environment variables."""

        return f"http://{self.endpoint}:{self.port}"

    def container_plan(self) -> DockerRunPlan:
        """Return the Docker plan for running the Tinyproxy sidecar."""

        return DockerRunPlan(
            name=self.container_name,
            image=self.image,
            network=self.network,
            mounts=(
                DockerBindMount(self.config_path, _CONTAINER_PROXY_CONFIG, True),
                DockerBindMount(self.filter_path, _CONTAINER_PROXY_FILTER, True),
            ),
            command=("tinyproxy", "-d", "-c", _CONTAINER_PROXY_CONFIG),
            labels={
                "org.agent-sandbox.kind": self.kind,
                "org.agent-sandbox.id": self.identifier,
                "org.agent-sandbox.role": "proxy",
            },
        )


@dataclass(frozen=True)
class ServicePlan:
    """Planned narrow TCP forwarding sidecar for one enabled service rule."""

    kind: InstanceKind
    identifier: str
    name: str
    network: str
    container_name: str
    target_host: str
    target_port: int
    sandbox_endpoint: str
    sandbox_port: int
    image: str = DEFAULT_SERVICE_IMAGE

    def container_plan(self) -> DockerRunPlan:
        """Return the Docker plan for a narrow service forwarding sidecar.

        MVP decision: non-HTTP TCP services are represented as one socat
        sidecar per enabled service, attached only to the owning sandbox/run
        network. The main container reaches the sidecar by the configured
        ``sandbox_endpoint`` network alias and ``sandbox_port``. This avoids
        host networking and avoids granting broad LAN access for a single rule.
        """

        return DockerRunPlan(
            name=self.container_name,
            image=self.image,
            network=self.network,
            network_aliases=(self.sandbox_endpoint,),
            command=(
                "-d",
                "-d",
                f"tcp-listen:{self.sandbox_port},fork,reuseaddr",
                f"tcp-connect:{self.target_host}:{self.target_port}",
            ),
            labels={
                "org.agent-sandbox.kind": self.kind,
                "org.agent-sandbox.id": self.identifier,
                "org.agent-sandbox.role": "service",
                "org.agent-sandbox.service": self.name,
            },
        )

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable representation for audit artifacts."""

        return {
            "name": self.name,
            "network": self.network,
            "container_name": self.container_name,
            "target_host": self.target_host,
            "target_port": self.target_port,
            "sandbox_endpoint": self.sandbox_endpoint,
            "sandbox_port": self.sandbox_port,
            "image": self.image,
        }


@dataclass(frozen=True)
class NetworkResources:
    """All planned network resources and artifacts for one instance."""

    kind: InstanceKind
    identifier: str
    network_name: str
    network_dir: Path
    allowlist: list[str]
    proxy: ProxyPlan
    services: list[ServicePlan] = field(default_factory=list)

    def audit_details(self) -> dict[str, Any]:
        """Return high-level, non-secret details for lifecycle audit events."""

        return {
            "network": self.network_name,
            "http_allowlist": list(self.allowlist),
            "proxy_config": self.proxy.config_path,
            "proxy_filter": self.proxy.filter_path,
            "services": [service.as_dict() for service in self.services],
        }


def effective_http_allowlist(config: Mapping[str, Any]) -> list[str]:
    """Return the effective HTTP/HTTPS allowlist in deterministic order."""

    raw = config.get("http_allowlist", [])
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise NetworkError("http_allowlist: must be a list of strings")
    allowlist: list[str] = []
    for index, item in enumerate(raw):
        if not isinstance(item, str) or not item.strip():
            raise NetworkError(f"http_allowlist[{index}]: must be a non-empty string")
        entry = item.strip()
        if entry not in allowlist:
            allowlist.append(entry)
    return allowlist


def render_tinyproxy_config(
    allowlist: Sequence[str],
    *,
    filter_path: str = _CONTAINER_PROXY_FILTER,
    port: int = DEFAULT_PROXY_PORT,
    listen: str = "0.0.0.0",
) -> str:
    """Render Tinyproxy configuration for the effective allowlist.

    Destination rules live in the companion filter file. The config enables
    default-deny filtering and points Tinyproxy at that rendered filter path.
    """

    _validate_port(port, "proxy port")
    normalized = _normalized_allowlist(allowlist)
    allowlist_comments = "\n".join(f"#   {entry}" for entry in normalized) or "#   <none>"
    template = _load_tinyproxy_template()
    return template.format(
        port=port,
        listen=listen,
        filter_path=filter_path,
        allowlist_comments=allowlist_comments,
    )


def render_tinyproxy_filter(allowlist: Sequence[str]) -> str:
    """Render a Tinyproxy extended-regex destination allowlist filter."""

    lines = ["# Generated by agent-sandbox; one allowlisted HTTP(S) destination per rule."]
    for entry in _normalized_allowlist(allowlist):
        escaped = re.escape(entry)
        lines.append(f"# {entry}")
        lines.append(rf"(^|://)([^/:]*\.)?{escaped}(:[0-9]+)?(/|$)")
    return "\n".join(lines) + "\n"


def proxy_environment(proxy: ProxyPlan, *, no_proxy: str = DEFAULT_NO_PROXY) -> dict[str, str]:
    """Return proxy environment variables for the main container."""

    return {
        "HTTP_PROXY": proxy.url,
        "HTTPS_PROXY": proxy.url,
        "NO_PROXY": no_proxy,
    }


def plan_network_resources(
    *,
    kind: InstanceKind,
    identifier: str,
    config: Mapping[str, Any],
    data_dir: str | Path,
) -> NetworkResources:
    """Plan per-instance network, proxy, and service resources."""

    network = network_name(kind, identifier)
    network_dir = Path(data_dir) / "network"
    allowlist = effective_http_allowlist(config)
    proxy = ProxyPlan(
        kind=kind,
        identifier=identifier,
        network=network,
        container_name=container_name(kind, identifier, role="proxy"),
        config_path=network_dir / "tinyproxy.conf",
        filter_path=network_dir / "tinyproxy.filter",
    )
    services = service_plans_from_config(config, kind=kind, identifier=identifier)
    return NetworkResources(
        kind=kind,
        identifier=identifier,
        network_name=network,
        network_dir=network_dir,
        allowlist=allowlist,
        proxy=proxy,
        services=services,
    )


def write_network_artifacts(resources: NetworkResources) -> None:
    """Write proxy allowlist/config and service-plan artifacts to state."""

    resources.network_dir.mkdir(parents=True, exist_ok=True)
    resources.proxy.config_path.write_text(
        render_tinyproxy_config(resources.allowlist, filter_path=_CONTAINER_PROXY_FILTER, port=resources.proxy.port),
        encoding="utf-8",
    )
    resources.proxy.filter_path.write_text(render_tinyproxy_filter(resources.allowlist), encoding="utf-8")
    (resources.network_dir / "allowlist.json").write_text(
        json.dumps(resources.allowlist, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (resources.network_dir / "services.json").write_text(
        json.dumps([service.as_dict() for service in resources.services], indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def service_plans_from_config(
    config: Mapping[str, Any],
    *,
    kind: InstanceKind,
    identifier: str,
) -> list[ServicePlan]:
    """Return narrow forwarding plans for enabled non-HTTP service rules."""

    raw_services = config.get("services", [])
    if raw_services is None:
        return []
    if not isinstance(raw_services, list):
        raise NetworkError("services: must be a list")

    network = network_name(kind, identifier)
    plans: list[ServicePlan] = []
    for index, service in enumerate(raw_services):
        if not isinstance(service, Mapping):
            raise NetworkError(f"services[{index}]: must be a mapping")
        if service.get("enabled", True) is False:
            continue
        plans.append(_service_plan_from_mapping(service, index=index, kind=kind, identifier=identifier, network=network))
    return plans


def start_network_resources(resources: NetworkResources, *, docker_client: DockerClient | None = None) -> None:
    """Create the Docker network and start proxy/service sidecars."""

    client = docker_client or DockerClient()
    client.network_create(resources.network_name)
    client.create_container(resources.proxy.container_plan())
    client.start_container(resources.proxy.container_name)
    for service in resources.services:
        client.create_container(service.container_plan())
        client.start_container(service.container_name)


def stop_network_resources(resources: NetworkResources, *, docker_client: DockerClient | None = None) -> None:
    """Remove proxy/service sidecars and the owning Docker network."""

    client = docker_client or DockerClient()
    for service in resources.services:
        client.remove_container(service.container_name, force=True)
    client.remove_container(resources.proxy.container_name, force=True)
    client.network_remove(resources.network_name)


def _service_plan_from_mapping(
    service: Mapping[str, Any],
    *,
    index: int,
    kind: InstanceKind,
    identifier: str,
    network: str,
) -> ServicePlan:
    name = _required_string(service, "name", index)
    target_host = _required_string(service, "host", index, fallback_key="target_host")
    target_port = _required_port(service, "port", index, fallback_key="target_port")
    sandbox_endpoint = _required_string(service, "sandbox_endpoint", index)
    sandbox_port = _required_port(service, "sandbox_port", index, fallback_key="local_port")
    if not _safe_docker_labelish(name):
        raise NetworkError(f"services[{index}].name: use letters, numbers, '.', '_' or '-'")
    if not _safe_docker_labelish(sandbox_endpoint):
        raise NetworkError(f"services[{index}].sandbox_endpoint: use letters, numbers, '.', '_' or '-'")
    return ServicePlan(
        kind=kind,
        identifier=identifier,
        name=name,
        network=network,
        container_name=container_name(kind, identifier, role=f"svc-{name}"),
        target_host=target_host,
        target_port=target_port,
        sandbox_endpoint=sandbox_endpoint,
        sandbox_port=sandbox_port,
    )


def _required_string(service: Mapping[str, Any], key: str, index: int, *, fallback_key: str | None = None) -> str:
    value = service.get(key)
    if value is None and fallback_key is not None:
        value = service.get(fallback_key)
        key = fallback_key
    if not isinstance(value, str) or not value:
        raise NetworkError(f"services[{index}].{key}: must be a non-empty string")
    if any(ch.isspace() for ch in value):
        raise NetworkError(f"services[{index}].{key}: must not contain whitespace")
    return value


def _required_port(service: Mapping[str, Any], key: str, index: int, *, fallback_key: str | None = None) -> int:
    value = service.get(key)
    if value is None and fallback_key is not None:
        value = service.get(fallback_key)
        key = fallback_key
    _validate_port(value, f"services[{index}].{key}")
    return int(value)


def _validate_port(value: Any, key_path: str) -> None:
    if not isinstance(value, int) or not (1 <= value <= 65535):
        raise NetworkError(f"{key_path}: must be an integer from 1 to 65535")


def _normalized_allowlist(allowlist: Sequence[str]) -> list[str]:
    normalized: list[str] = []
    for index, item in enumerate(allowlist):
        if not isinstance(item, str) or not item.strip():
            raise NetworkError(f"http_allowlist[{index}]: must be a non-empty string")
        entry = item.strip()
        if entry not in normalized:
            normalized.append(entry)
    return normalized


def _load_tinyproxy_template() -> str:
    if _TINYPROXY_TEMPLATE.exists():
        return _TINYPROXY_TEMPLATE.read_text(encoding="utf-8")
    return (
        "User tinyproxy\n"
        "Group tinyproxy\n"
        "Port {port}\n"
        "Listen {listen}\n"
        "Timeout 600\n"
        "LogLevel Info\n"
        "PidFile \"/tmp/tinyproxy.pid\"\n"
        "Allow 0.0.0.0/0\n"
        "ConnectPort 443\n"
        "ConnectPort 80\n"
        "Filter \"{filter_path}\"\n"
        "FilterURLs On\n"
        "FilterExtended On\n"
        "FilterDefaultDeny Yes\n"
        "# Effective HTTP/HTTPS allowlist:\n"
        "{allowlist_comments}\n"
    )


def _safe_docker_labelish(value: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", value))
