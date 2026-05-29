from __future__ import annotations

from pathlib import Path

import pytest

from agent_sandbox.docker import (
    DockerBindMount,
    DockerClient,
    DockerError,
    DockerRunPlan,
    attach_tmux_args,
    container_name,
    create_container_plan,
    egress_network_name,
    internal_network_name,
    network_connect_args,
    network_create_args,
    network_name,
)
from agent_sandbox.images import DEFAULT_BASE_IMAGE, ImageError, build_base_image_plan, select_image


def test_main_container_create_plan_includes_required_hardening_flags(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    mount = DockerBindMount(source=workspace, target="/workspace", read_only=True)

    plan = create_container_plan(
        kind="sandbox",
        identifier="dev",
        image="agent-sandbox/base:latest",
        mounts=[mount],
        env={"PI_HOME": "/home/agent/.pi"},
        command=["tmux", "new", "-A", "-s", "agent-sandbox"],
    )

    args = plan.create_args()
    assert args[:2] == ["docker", "create"]
    assert "--user" in args
    assert "1000:1000" in args
    assert "--cap-drop=ALL" in args
    assert "--security-opt=no-new-privileges" in args
    assert ["--network", "agent-sandbox-sandbox-dev"] == args[args.index("--network") : args.index("--network") + 2]
    assert ["--mount", mount.to_mount_flag()] == args[args.index("--mount") : args.index("--mount") + 2]
    assert ["--env", "PI_HOME=/home/agent/.pi"] == args[args.index("--env") : args.index("--env") + 2]
    image_index = args.index("agent-sandbox/base:latest")
    assert args[image_index:] == ["agent-sandbox/base:latest", "tmux", "new", "-A", "-s", "agent-sandbox"]


def test_docker_create_plan_excludes_forbidden_flags_and_host_namespaces(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    plan = create_container_plan(
        kind="run",
        identifier="20260101T000000Z-abcdef",
        mounts=[DockerBindMount(source=workspace, target="/workspace", read_only=False)],
        command=["pi", "--version"],
    )

    args = plan.create_args()
    joined = " ".join(args)
    assert "--privileged" not in args
    assert "--network host" not in joined
    assert "--pid=host" not in args
    assert "--userns=host" not in args
    assert "/var/run/docker.sock" not in joined


def test_planner_rejects_docker_socket_mount_even_if_bypassing_config_validation(tmp_path: Path):
    docker_sock = tmp_path / "docker.sock"
    docker_sock.touch()
    plan = DockerRunPlan(
        name="agent-sandbox-run-test",
        image=DEFAULT_BASE_IMAGE,
        network="agent-sandbox-run-test",
        mounts=[DockerBindMount(source=docker_sock, target="/var/run/docker.sock", read_only=True)],
        command=["true"],
    )

    with pytest.raises(DockerError, match="Docker socket"):
        plan.create_args()


def test_resource_names_are_per_sandbox_or_run_and_filesystem_safe():
    assert network_name("sandbox", "dev") == "agent-sandbox-sandbox-dev"
    assert container_name("sandbox", "dev") == "agent-sandbox-sandbox-dev-main"
    assert network_name("run", "20260101T000000Z-abcdef") == "agent-sandbox-run-20260101T000000Z-abcdef"
    assert container_name("run", "20260101T000000Z-abcdef") == "agent-sandbox-run-20260101T000000Z-abcdef-main"

    with pytest.raises(DockerError, match="invalid"):
        network_name("sandbox", "../bad")


def test_role_aware_network_names_preserve_legacy_helper():
    assert network_name("sandbox", "dev") == "agent-sandbox-sandbox-dev"
    assert network_name("sandbox", "dev", role="internal") == "agent-sandbox-sandbox-dev-internal"
    assert network_name("sandbox", "dev", role="egress") == "agent-sandbox-sandbox-dev-egress"
    assert internal_network_name("run", "20260101T000000Z-abcdef") == (
        "agent-sandbox-run-20260101T000000Z-abcdef-internal"
    )
    assert egress_network_name("run", "20260101T000000Z-abcdef") == (
        "agent-sandbox-run-20260101T000000Z-abcdef-egress"
    )

    with pytest.raises(DockerError, match="invalid network role"):
        network_name("sandbox", "dev", role="bad")  # type: ignore[arg-type]


def test_network_create_args_support_internal_networks():
    assert network_create_args("agent-sandbox-sandbox-dev-internal", internal=True) == [
        "docker",
        "network",
        "create",
        "--driver",
        "bridge",
        "--internal",
        "agent-sandbox-sandbox-dev-internal",
    ]
    assert network_create_args("agent-sandbox-sandbox-dev-egress") == [
        "docker",
        "network",
        "create",
        "--driver",
        "bridge",
        "agent-sandbox-sandbox-dev-egress",
    ]


def test_network_connect_args_support_optional_aliases():
    assert network_connect_args(
        "agent-sandbox-sandbox-dev-egress",
        "agent-sandbox-sandbox-dev-proxy",
        aliases=["proxy", "http-proxy"],
    ) == [
        "docker",
        "network",
        "connect",
        "--alias",
        "proxy",
        "--alias",
        "http-proxy",
        "agent-sandbox-sandbox-dev-egress",
        "agent-sandbox-sandbox-dev-proxy",
    ]

    with pytest.raises(DockerError, match="network alias"):
        network_connect_args("agent-sandbox-sandbox-dev-egress", "agent-sandbox-sandbox-dev-proxy", aliases=["--bad"])


def test_tmux_attach_args_use_docker_exec_interactive():
    assert attach_tmux_args("agent-sandbox-sandbox-dev-main") == [
        "docker",
        "exec",
        "-it",
        "agent-sandbox-sandbox-dev-main",
        "tmux",
        "attach",
        "-t",
        "agent-sandbox",
    ]


def test_docker_client_uses_injected_executor_without_requiring_docker():
    calls: list[list[str]] = []

    def fake_executor(argv: list[str]):
        calls.append(argv)
        return 0

    client = DockerClient(executor=fake_executor)
    result = client.network_create("agent-sandbox-sandbox-dev")

    assert result == 0
    assert calls == [["docker", "network", "create", "--driver", "bridge", "agent-sandbox-sandbox-dev"]]


def test_select_image_uses_config_or_default():
    assert select_image({}) == DEFAULT_BASE_IMAGE
    assert select_image({"image": "custom/image:dev"}) == "custom/image:dev"

    with pytest.raises(ImageError, match="image"):
        select_image({"image": ""})


def test_base_image_build_plan_points_at_container_assets():
    plan = build_base_image_plan(tag="agent-sandbox/base:test")

    assert plan.args()[:3] == ["docker", "build", "-f"]
    assert plan.dockerfile.name == "Dockerfile.base"
    assert plan.context.name == "containers"
    assert "agent-sandbox/base:test" in plan.args()


def test_base_image_assets_create_and_use_non_root_agent_user():
    plan = build_base_image_plan(tag="agent-sandbox/base:test")
    dockerfile = plan.dockerfile.read_text(encoding="utf-8")

    assert "groupadd" in dockerfile
    assert "useradd" in dockerfile
    assert "USER agent:agent" in dockerfile
    assert "NOPASSWD" not in dockerfile


def test_entrypoint_starts_tmux_without_command_and_execs_ephemeral_command():
    entrypoint = (build_base_image_plan().context / "entrypoint.sh").read_text(encoding="utf-8")

    assert 'if [[ "$#" -gt 0 ]]' in entrypoint
    assert 'exec "$@"' in entrypoint
    assert "tmux new-session -A -s" in entrypoint
