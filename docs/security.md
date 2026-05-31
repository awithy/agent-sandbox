# Security model and limitations

agent-sandbox reduces accidental host damage, credential mutation, and unwanted network access. It does not make Docker a perfect security boundary against a determined adversary or a container-runtime escape.

## Host and Docker assumptions

The current product targets one host user with a working rootless Docker daemon. It does not implement host multi-user access control, privileged broker processes, SSH access into sandboxes, or kernel-level sandboxing beyond Docker/rootless hardening.

Generated plans intentionally avoid:

- privileged containers;
- host network, PID, or user namespace sharing;
- Docker socket mounts;
- implicit host home mounts;
- broad host filesystem access;
- passwordless sudo in the base image.

Main containers include dropped capabilities and `no-new-privileges` in Docker command plans.

## Filesystem access

Only configured mounts are passed to Docker. Mount sources must exist, resolve safely, and are rejected when they point at the Docker socket, filesystem root, the host home directory, or a parent of the host home directory unless a documented explicit opt-in applies.

Prefer workspace-only mounts and read-only mounts for review/automation runs.

## Credentials

pi credentials are copied into per-instance state before runtime starts. The container sees the copied directory, not the live host source. The only supported write-back path is explicit `agent-sandbox auth export NAME` with a configured destination.

Do not put raw secrets in `env` unless you accept that effective config, shell history, tool output, or retained sessions may expose them.

## Network posture

The AS-1 network model keeps the main container on an internal-only Docker network. HTTP(S) access goes through a sidecar proxy in either allowlist mode or public-open mode with private CIDR denial by default. Non-HTTP access requires explicit named service sidecars.

Unsupported shortcuts include host networking, privileged firewall mutation, and arbitrary raw TCP/UDP internet egress from the main container.

## Sensitive retained artifacts

Retained logs, command output, effective configs, network artifacts, and pi session files may contain prompts, source snippets, service responses, access tokens, or other sensitive material. Audit helpers avoid intentionally recording credential contents and raw environment values, but all state/log roots should be treated as sensitive.

Default roots:

- `~/.local/share/agent-sandbox/`
- `~/.local/state/agent-sandbox/`

Use `agent-sandbox prune` to remove expired artifacts according to per-instance retention metadata.
