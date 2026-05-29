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
DEFAULT_PROXY_IMAGE = "agent-sandbox/squid-proxy:latest"
DEFAULT_SERVICE_IMAGE = "alpine/socat:latest"
DEFAULT_NO_PROXY = "localhost,127.0.0.1"
_TINYPROXY_TEMPLATE = Path(__file__).resolve().parent.parent / "containers" / "tinyproxy.conf.tmpl"
_CONTAINER_TINYPROXY_FILTER = "/etc/tinyproxy/filter"
_CONTAINER_SQUID_CONFIG = "/etc/squid/squid.conf"
_HTTP_MODES = {"allowlist", "open", "none"}
_PRIVATE_IPV4_CIDRS = (
    "0.0.0.0/8",
    "10.0.0.0/8",
    "100.64.0.0/10",
    "127.0.0.0/8",
    "169.254.0.0/16",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "224.0.0.0/4",
    "240.0.0.0/4",
)
_PRIVATE_IPV6_CIDRS = (
    "::1/128",
    "fc00::/7",
    "fe80::/10",
)


@dataclass(frozen=True)
class HttpPolicy:
    """Normalized HTTP(S) proxy policy for one sandbox/run."""

    mode: Literal["allowlist", "open", "none"] = "allowlist"
    deny_private: bool = True
    proxy_image: str = DEFAULT_PROXY_IMAGE

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable policy summary."""

        return {"mode": self.mode, "deny_private": self.deny_private, "proxy_image": self.proxy_image}


@dataclass(frozen=True)
class ProxyPlan:
    """Planned per-instance Squid proxy sidecar and rendered config paths."""

    kind: InstanceKind
    identifier: str
    network: str
    container_name: str
    config_path: Path
    filter_path: Path | None
    policy: HttpPolicy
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
        """Return the Docker plan for running the Squid proxy sidecar."""

        mounts = (DockerBindMount(self.config_path, _CONTAINER_SQUID_CONFIG, True),)
        return DockerRunPlan(
            name=self.container_name,
            image=self.image,
            network=self.network,
            mounts=mounts,
            command=("squid", "-N", "-f", _CONTAINER_SQUID_CONFIG),
            labels={
                "org.agent-sandbox.kind": self.kind,
                "org.agent-sandbox.id": self.identifier,
                "org.agent-sandbox.role": "proxy",
                "org.agent-sandbox.proxy-engine": "squid",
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
    http_policy: HttpPolicy
    proxy: ProxyPlan | None
    services: list[ServicePlan] = field(default_factory=list)

    def audit_details(self) -> dict[str, Any]:
        """Return high-level, non-secret details for lifecycle audit events."""

        details: dict[str, Any] = {
            "network": self.network_name,
            "http_policy": self.http_policy.as_dict(),
            "http_allowlist": list(self.allowlist),
            "services": [service.as_dict() for service in self.services],
        }
        if self.proxy is not None:
            details["proxy_config"] = self.proxy.config_path
            if self.proxy.filter_path is not None:
                details["proxy_filter"] = self.proxy.filter_path
        return details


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
    filter_path: str = _CONTAINER_TINYPROXY_FILTER,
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


def http_policy_from_config(config: Mapping[str, Any]) -> HttpPolicy:
    """Return normalized HTTP(S) policy from an effective config mapping."""

    network = config.get("network", {})
    if network is None:
        network = {}
    if not isinstance(network, Mapping):
        raise NetworkError("network: must be a mapping")
    http = network.get("http", {})
    if http is None:
        http = {}
    if not isinstance(http, Mapping):
        raise NetworkError("network.http: must be a mapping")

    mode = http.get("mode", "allowlist")
    if mode not in _HTTP_MODES:
        allowed = ", ".join(sorted(_HTTP_MODES))
        raise NetworkError(f"network.http.mode: must be one of {allowed}")
    deny_private = http.get("deny_private", True)
    if not isinstance(deny_private, bool):
        raise NetworkError("network.http.deny_private: must be a boolean")
    proxy_image = http.get("proxy_image", DEFAULT_PROXY_IMAGE)
    if not isinstance(proxy_image, str) or not proxy_image:
        raise NetworkError("network.http.proxy_image: must be a non-empty string")
    return HttpPolicy(mode=mode, deny_private=deny_private, proxy_image=proxy_image)


def render_squid_config(
    allowlist: Sequence[str],
    *,
    policy: HttpPolicy | Mapping[str, Any] | None = None,
    port: int = DEFAULT_PROXY_PORT,
) -> str | None:
    """Render deterministic Squid policy for allowlist/open/none HTTP modes.

    Squid is used for AS-1 because it can apply destination CIDR ACLs after DNS
    resolution. ``none`` mode returns ``None`` to signal that no proxy sidecar or
    proxy environment should be planned.
    """

    _validate_port(port, "proxy port")
    http_policy = _coerce_http_policy(policy)
    if http_policy.mode == "none":
        return None

    normalized = _normalized_allowlist(allowlist)
    lines = [
        "# Generated by agent-sandbox; do not edit.",
        f"# HTTP policy mode: {http_policy.mode}",
        f"# deny_private: {str(http_policy.deny_private).lower()}",
        f"http_port {port}",
        "visible_hostname agent-sandbox-proxy",
        "access_log stdio:/dev/stdout",
        "cache_log /dev/stderr",
        "pid_filename /tmp/squid.pid",
        "cache deny all",
        "acl SSL_ports port 443",
        "acl Safe_ports port 80",
        "acl Safe_ports port 443",
        "http_access deny !Safe_ports",
        "http_access deny CONNECT !SSL_ports",
    ]
    if http_policy.deny_private:
        lines.extend(_squid_private_deny_lines())
    if http_policy.mode == "allowlist":
        if normalized:
            lines.append("acl allowed_domains dstdomain " + " ".join(_squid_domain_acl_entries(normalized)))
            lines.append("http_access allow allowed_domains")
        lines.append("http_access deny all")
    elif http_policy.mode == "open":
        lines.append("http_access allow all")
        lines.append("http_access deny all")
    return "\n".join(lines) + "\n"


def proxy_environment(proxy: ProxyPlan | None, *, no_proxy: str = DEFAULT_NO_PROXY) -> dict[str, str]:
    """Return proxy environment variables for the main container.

    HTTP mode ``none`` has no proxy sidecar and therefore contributes no proxy
    variables. Lowercase variants are included for tools that only honor those
    names.
    """

    if proxy is None:
        return {}
    return {
        "HTTP_PROXY": proxy.url,
        "HTTPS_PROXY": proxy.url,
        "NO_PROXY": no_proxy,
        "http_proxy": proxy.url,
        "https_proxy": proxy.url,
        "no_proxy": no_proxy,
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
    http_policy = http_policy_from_config(config)
    proxy = None
    if http_policy.mode != "none":
        proxy = ProxyPlan(
            kind=kind,
            identifier=identifier,
            network=network,
            container_name=container_name(kind, identifier, role="proxy"),
            config_path=network_dir / "squid.conf",
            filter_path=network_dir / "tinyproxy.filter",
            policy=http_policy,
            image=http_policy.proxy_image,
        )
    services = service_plans_from_config(config, kind=kind, identifier=identifier)
    return NetworkResources(
        kind=kind,
        identifier=identifier,
        network_name=network,
        network_dir=network_dir,
        allowlist=allowlist,
        http_policy=http_policy,
        proxy=proxy,
        services=services,
    )


def write_network_artifacts(resources: NetworkResources) -> None:
    """Write proxy policy/config and service-plan artifacts to state."""

    resources.network_dir.mkdir(parents=True, exist_ok=True)
    proxy_config = None if resources.proxy is None else render_squid_config(
        resources.allowlist,
        policy=resources.http_policy,
        port=resources.proxy.port,
    )
    if resources.proxy is not None and proxy_config is not None:
        resources.proxy.config_path.write_text(proxy_config, encoding="utf-8")
        # Compatibility artifact for older MVP diagnostics/tests. Runtime uses
        # Squid, but the file still summarizes the effective allowlist.
        if resources.proxy.filter_path is not None:
            resources.proxy.filter_path.write_text(render_tinyproxy_filter(resources.allowlist), encoding="utf-8")
        (resources.network_dir / "tinyproxy.conf").write_text(
            render_tinyproxy_config(resources.allowlist, filter_path=_CONTAINER_TINYPROXY_FILTER, port=resources.proxy.port),
            encoding="utf-8",
        )
    (resources.network_dir / "http-policy.json").write_text(
        json.dumps(
            {**resources.http_policy.as_dict(), "allowlist": resources.allowlist, "proxy_config": str(resources.proxy.config_path) if resources.proxy else None},
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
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
    if resources.proxy is not None:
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
    if resources.proxy is not None:
        client.remove_container(resources.proxy.container_name, force=True)
    client.network_remove(resources.network_name)


def _coerce_http_policy(policy: HttpPolicy | Mapping[str, Any] | None) -> HttpPolicy:
    if policy is None:
        return HttpPolicy()
    if isinstance(policy, HttpPolicy):
        return policy
    return http_policy_from_config({"network": {"http": dict(policy)}})


def _squid_private_deny_lines() -> list[str]:
    lines = ["# Deny private, loopback, link-local, multicast, and reserved destinations."]
    for cidr in _PRIVATE_IPV4_CIDRS:
        lines.append(f"acl private_dst dst {cidr}")
    for cidr in _PRIVATE_IPV6_CIDRS:
        lines.append(f"acl private6_dst dst {cidr}")
    lines.extend(["http_access deny private_dst", "http_access deny private6_dst"])
    return lines


def _squid_domain_acl_entries(allowlist: Sequence[str]) -> list[str]:
    entries: list[str] = []
    for domain in allowlist:
        normalized = domain.strip().lower().lstrip(".")
        for entry in (normalized, f".{normalized}"):
            if entry not in entries:
                entries.append(entry)
    return entries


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
