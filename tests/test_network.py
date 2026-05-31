from __future__ import annotations

import json
from pathlib import Path

import yaml

from agent_sandbox.audit import list_events
from agent_sandbox.config import resolve_named_sandbox_config
from agent_sandbox.docker import DockerClient, egress_network_name, internal_network_name, network_name
from agent_sandbox.lifecycle import prepare_named_sandbox
from agent_sandbox.network import (
    DEFAULT_PROXY_PORT,
    HttpPolicy,
    plan_network_resources,
    proxy_environment,
    render_squid_config,
    render_tinyproxy_config,
    render_tinyproxy_filter,
    service_plans_from_config,
    write_network_artifacts,
)
from agent_sandbox.state import StatePaths


def write_yaml(path: Path, data: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


def test_tinyproxy_rendering_contains_only_effective_allowlist_entries():
    allowlist = ["api.example.com", "github.com"]

    config = render_tinyproxy_config(allowlist, filter_path="/etc/tinyproxy/filter")
    filter_text = render_tinyproxy_filter(allowlist)

    assert f"Port {DEFAULT_PROXY_PORT}" in config
    assert "FilterDefaultDeny Yes" in config
    assert "Filter \"/etc/tinyproxy/filter\"" in config
    assert "api.example.com" in config
    assert "github.com" in config
    assert "not-selected.example" not in config
    assert "api.example.com" in filter_text
    assert "github.com" in filter_text
    assert "not-selected.example" not in filter_text


def test_proxy_environment_points_to_per_instance_proxy_endpoint():
    resources = plan_network_resources(
        kind="sandbox",
        identifier="dev",
        config={"http_allowlist": ["api.example.com"], "services": []},
        data_dir=Path("/tmp/state"),
    )

    env = proxy_environment(resources.proxy)

    assert env == {
        "HTTP_PROXY": "http://proxy:8888",
        "HTTPS_PROXY": "http://proxy:8888",
        "NO_PROXY": "localhost,127.0.0.1",
        "http_proxy": "http://proxy:8888",
        "https_proxy": "http://proxy:8888",
        "no_proxy": "localhost,127.0.0.1",
    }
    assert resources.proxy is not None
    assert resources.proxy.network == "agent-sandbox-sandbox-dev-internal"
    assert resources.proxy.egress_attachment is not None
    assert resources.proxy.egress_attachment.network == "agent-sandbox-sandbox-dev-egress"


def test_as1_topology_plans_internal_main_network_and_dual_homed_sidecars(tmp_path: Path):
    resources = plan_network_resources(
        kind="sandbox",
        identifier="dev",
        config={
            "network": {"http": {"mode": "open"}},
            "services": [
                {
                    "name": "dev-postgres",
                    "host": "db.internal",
                    "port": 5432,
                    "sandbox_endpoint": "postgres",
                    "sandbox_port": 5432,
                }
            ],
        },
        data_dir=tmp_path,
    )

    assert resources.internal_network_name == "agent-sandbox-sandbox-dev-internal"
    assert resources.egress_network_name == "agent-sandbox-sandbox-dev-egress"
    assert resources.network_name == resources.internal_network_name
    assert resources.proxy is not None
    proxy_plan = resources.proxy.container_plan()
    assert proxy_plan.network == resources.internal_network_name
    assert proxy_plan.network_aliases == ("proxy",)
    assert resources.proxy.egress_attachment is not None
    assert resources.proxy.egress_attachment.network == resources.egress_network_name
    service = resources.services[0]
    service_plan = service.container_plan()
    assert service_plan.network == resources.internal_network_name
    assert service_plan.network_aliases == ("postgres",)
    assert service.egress_attachment is not None
    assert service.egress_attachment.network == resources.egress_network_name


def test_http_none_with_enabled_services_has_no_proxy_but_still_has_service_egress(tmp_path: Path):
    resources = plan_network_resources(
        kind="sandbox",
        identifier="dev",
        config={
            "network": {"http": {"mode": "none"}},
            "services": [
                {
                    "name": "ssh-bastion",
                    "host": "bastion.internal",
                    "port": 22,
                    "sandbox_endpoint": "ssh-bastion",
                    "sandbox_port": 2222,
                }
            ],
        },
        data_dir=tmp_path,
    )

    assert resources.proxy is None
    assert resources.egress_network_name == "agent-sandbox-sandbox-dev-egress"
    assert resources.services[0].egress_attachment is not None


def test_network_artifacts_record_as1_topology(tmp_path: Path):
    resources = plan_network_resources(
        kind="sandbox",
        identifier="dev",
        config={"network": {"http": {"mode": "open"}}},
        data_dir=tmp_path,
    )

    write_network_artifacts(resources)

    topology = json.loads((tmp_path / "network" / "topology.json").read_text(encoding="utf-8"))
    assert topology["main"] == {"network": "agent-sandbox-sandbox-dev-internal"}
    assert topology["internal_network"] == {"name": "agent-sandbox-sandbox-dev-internal", "internal": True}
    assert topology["egress_network"] == {"name": "agent-sandbox-sandbox-dev-egress", "internal": False}
    assert topology["proxy"]["endpoint"] == "proxy"
    assert topology["proxy"]["egress_attachment"]["network"] == "agent-sandbox-sandbox-dev-egress"


def test_squid_allowlist_mode_renders_domains_and_private_cidr_denies():
    config = render_squid_config(
        ["github.com", "api.example.com"],
        policy=HttpPolicy(mode="allowlist", deny_private=True),
    )

    assert config is not None
    assert "# HTTP policy mode: allowlist" in config
    assert "acl allowed_domains dstdomain github.com .github.com api.example.com .api.example.com" in config
    assert "http_access allow allowed_domains" in config
    assert "http_access deny all" in config
    assert "acl private_dst dst 10.0.0.0/8" in config
    assert "acl private_dst dst 169.254.0.0/16" in config
    assert "acl private6_dst dst fc00::/7" in config
    assert "http_access deny private_dst" in config
    assert config.index("http_access deny private_dst") < config.index("http_access allow allowed_domains")


def test_squid_open_mode_allows_public_http_while_denying_private_ranges():
    config = render_squid_config([], policy=HttpPolicy(mode="open", deny_private=True))

    assert config is not None
    assert "# HTTP policy mode: open" in config
    assert "acl allowed_domains" not in config
    assert "http_access allow all" in config
    assert "acl private_dst dst 192.168.0.0/16" in config
    assert "acl private6_dst dst fe80::/10" in config
    assert config.index("http_access deny private_dst") < config.index("http_access allow all")


def test_proxy_disabled_mode_plans_no_proxy_or_proxy_environment(tmp_path: Path):
    resources = plan_network_resources(
        kind="sandbox",
        identifier="dev",
        config={"network": {"http": {"mode": "none", "deny_private": True}}},
        data_dir=tmp_path,
    )

    assert resources.http_policy.mode == "none"
    assert resources.proxy is None
    assert proxy_environment(resources.proxy) == {}
    assert render_squid_config([], policy=resources.http_policy) is None


def test_non_http_service_plans_include_only_enabled_services_and_are_narrow():
    config = {
        "services": [
            {
                "name": "dev-postgres",
                "host": "db.internal",
                "port": 5432,
                "sandbox_endpoint": "postgres",
                "sandbox_port": 5432,
                "enabled": True,
            },
            {
                "name": "disabled-redis",
                "host": "redis.internal",
                "port": 6379,
                "sandbox_endpoint": "redis",
                "sandbox_port": 6379,
                "enabled": False,
            },
        ]
    }

    plans = service_plans_from_config(config, kind="sandbox", identifier="dev")

    assert len(plans) == 1
    plan = plans[0]
    assert plan.name == "dev-postgres"
    assert plan.network == "agent-sandbox-sandbox-dev-internal"
    assert plan.target_host == "db.internal"
    assert plan.target_port == 5432
    assert plan.sandbox_endpoint == "postgres"
    assert plan.sandbox_port == 5432
    args = plan.container_plan().create_args()
    assert "--network" in args
    assert "agent-sandbox-sandbox-dev-internal" in args
    assert ["--network-alias", "postgres"] == args[args.index("--network-alias") : args.index("--network-alias") + 2]
    assert "tcp-listen:5432,fork,reuseaddr" in args
    assert "tcp-connect:db.internal:5432" in args
    assert "redis.internal" not in " ".join(args)


def test_each_sandbox_and_run_gets_separate_network_and_resource_names():
    dev = plan_network_resources(kind="sandbox", identifier="dev", config={}, data_dir=Path("/tmp/dev"))
    other = plan_network_resources(kind="sandbox", identifier="other", config={}, data_dir=Path("/tmp/other"))
    run = plan_network_resources(
        kind="run",
        identifier="20260101T000000Z-abcdef",
        config={},
        data_dir=Path("/tmp/run"),
    )

    assert dev.internal_network_name == internal_network_name("sandbox", "dev")
    assert dev.egress_network_name == egress_network_name("sandbox", "dev")
    assert dev.legacy_network_name == network_name("sandbox", "dev")
    assert other.internal_network_name == internal_network_name("sandbox", "other")
    assert run.internal_network_name == internal_network_name("run", "20260101T000000Z-abcdef")
    assert len({dev.internal_network_name, other.internal_network_name, run.internal_network_name}) == 3
    assert dev.proxy is not None
    assert other.proxy is not None
    assert run.proxy is not None
    assert len({dev.proxy.container_name, other.proxy.container_name, run.proxy.container_name}) == 3


def test_prepare_named_sandbox_writes_proxy_and_service_artifacts_and_audit_event(tmp_path: Path):
    project = write_yaml(
        tmp_path / "project" / "agent-sandbox.yaml",
        {
            "profiles": {"provider": {"http_allowlist": ["api.example.com"]}},
            "sandboxes": {
                "dev": {
                    "profiles": ["provider"],
                    "http_allowlist": ["github.com"],
                    "services": [
                        {
                            "name": "dev-postgres",
                            "host": "db.internal",
                            "port": 5432,
                            "sandbox_endpoint": "postgres",
                            "sandbox_port": 5432,
                        }
                    ],
                }
            },
        },
    )

    instance = prepare_named_sandbox(
        "dev",
        state_paths=StatePaths.for_home(tmp_path / "home"),
        host_config_path=tmp_path / "missing-host.yaml",
        project_config_path=project,
    )

    network_dir = instance.data_dir / "network"
    assert (network_dir / "squid.conf").exists()
    assert (network_dir / "tinyproxy.conf").exists()
    squid_text = (network_dir / "squid.conf").read_text(encoding="utf-8")
    filter_text = (network_dir / "tinyproxy.filter").read_text(encoding="utf-8")
    assert "api.example.com" in squid_text
    assert "github.com" in squid_text
    assert "api.example.com" in filter_text
    assert "github.com" in filter_text
    services = json.loads((network_dir / "services.json").read_text(encoding="utf-8"))
    assert services[0]["name"] == "dev-postgres"
    assert services[0]["network"] == "agent-sandbox-sandbox-dev-internal"
    assert services[0]["egress_attachment"]["network"] == "agent-sandbox-sandbox-dev-egress"
    events = list_events(instance)
    assert any(event["action"] == "network.prepare" for event in events)


def test_docker_network_create_and_remove_use_injected_executor():
    calls: list[list[str]] = []
    client = DockerClient(executor=lambda argv: calls.append(argv) or 0)

    client.network_create("agent-sandbox-sandbox-dev-internal", internal=True)
    client.network_remove("agent-sandbox-sandbox-dev-internal")

    assert calls == [
        ["docker", "network", "create", "--driver", "bridge", "--internal", "agent-sandbox-sandbox-dev-internal"],
        ["docker", "network", "rm", "agent-sandbox-sandbox-dev-internal"],
    ]


def test_effective_allowlist_comes_from_profiles_and_sandbox_before_network_planning(tmp_path: Path):
    project = write_yaml(
        tmp_path / "agent-sandbox.yaml",
        {
            "http_allowlist": ["global.example"],
            "profiles": {"provider": {"http_allowlist": ["api.example.com", "global.example"]}},
            "sandboxes": {"dev": {"profiles": ["provider"], "http_allowlist": ["dev.example"]}},
        },
    )

    resolved = resolve_named_sandbox_config(
        "dev",
        host_config_path=tmp_path / "missing-host.yaml",
        project_config_path=project,
    )
    resources = plan_network_resources(kind="sandbox", identifier="dev", config=resolved.config, data_dir=tmp_path)

    assert resources.allowlist == ["global.example", "api.example.com", "dev.example"]
