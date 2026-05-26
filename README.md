# agent-sandbox

`agent-sandbox` is a local sandbox manager for running the [pi coding agent](https://github.com/earendil-works/pi) in isolated Docker-based environments.

The goal is to make it easy to run interactive and ephemeral pi agents with:

- a hardened container boundary,
- no root execution inside the sandbox,
- controlled network egress,
- persistent project workspaces and pi session history,
- copied pi credentials/configuration from the host user,
- tmux-based interactive sessions, and
- auditable runtime logs.

This repository is currently in the design/MVP planning stage.

## Goals

The MVP targets a single host user running rootless Docker. It should support both:

1. **Interactive sandboxes** for attaching to a tmux session and working with pi directly.
2. **Ephemeral/batch sandboxes** suitable for automation, such as systemd timers that run a pi task and then shut down.

The system is intended to reduce accidental damage, isolate untrusted model-generated commands, and protect host secrets. It is not intended to be a perfect security boundary against a determined adversary.

Retained logs and pi session files may contain sensitive prompts, command output, or service responses. The CLI avoids intentionally writing credential contents or raw environment values to audit events, but users should treat retained artifacts as sensitive.

## Core concepts

### Sandbox container

Each sandbox runs pi inside a Docker container using a non-root user. The container should run with dropped capabilities and no elevated Docker permissions. The active agent should not have direct access to the host filesystem except for explicitly configured mounts.

### tmux session

Interactive use happens through tmux inside the sandbox. The host CLI attaches to the sandbox tmux session without requiring SSH for the MVP.

### pi state

Pi credentials are copied from the host user's pi configuration into sandbox-specific state. Pi sessions are persisted separately so conversation history can survive container restarts and be inspected later.

### Controlled network access

Sandboxes should not have direct unrestricted internet access. HTTP/HTTPS egress is routed through a per-sandbox proxy with allowlisted destinations. Non-HTTP services, such as databases, are exposed only through explicit per-sandbox service access rules.

### Profiles

Network allowlists, package/tooling needs, and other common settings are reusable through named profiles. Built-in optional profiles are provided for `openai`, `anthropic`, `npm`, and `github`; they are not applied unless selected by a sandbox/run config or `agent-sandbox run --profile ...`.

Minimal project config example:

```yaml
sandboxes:
  dev:
    profiles: [openai, github]
    mounts:
      - name: project
        source: .
        target: /workspace
        mode: rw

runs:
  audit:
    profiles: [anthropic, npm]
```

Project-local `profiles:` entries can add or override reusable settings. Profile and sandbox/run allowlists are merged deterministically and de-duplicated while preserving first occurrence.

## Planned CLI shape

The exact command syntax may change, but the MVP should support commands similar to:

```bash
agent-sandbox init
agent-sandbox build
agent-sandbox create NAME
agent-sandbox start NAME
agent-sandbox attach NAME
agent-sandbox stop NAME
agent-sandbox rm NAME
agent-sandbox list

agent-sandbox run NAME --ephemeral -- pi -p "Review recent changes and write REVIEW.md"
agent-sandbox logs NAME
agent-sandbox sessions NAME
agent-sandbox auth export NAME
agent-sandbox prune
```

## Configuration

The project is expected to use YAML configuration, likely with:

- project-local config: `agent-sandbox.yaml`
- optional host-user defaults: `~/.config/agent-sandbox/config.yaml`

Configuration should cover:

- sandbox definitions,
- mounted paths,
- selected profiles,
- HTTP/HTTPS allowlists,
- non-HTTP service access,
- image/build requirements,
- pi credential/session behavior,
- audit logging, and
- retention policy.

See [`docs/mvp-specs.md`](docs/mvp-specs.md) for the full MVP requirements.

## Initial design decisions

- Use rootless Docker for the MVP.
- Use a host CLI wrapper rather than SSH for attaching to sandboxes.
- Use tmux inside the container.
- Copy pi credentials into sandbox-specific state rather than live-mounting the host `~/.pi` directory.
- Persist pi session history per sandbox/run.
- Use a per-sandbox HTTP proxy, initially Tinyproxy, for outbound HTTP/HTTPS allowlisting.
- Support explicit non-HTTP access rules for services such as databases.
- Support persistent sandboxes and ephemeral runs.
- Retain logs/session artifacts for 30 days by default.

## Documentation

- [`docs/mvp-specs.md`](docs/mvp-specs.md) — MVP requirements and product behavior.

## Security posture

`agent-sandbox` is designed to provide practical local isolation for model-driven development workflows. It should substantially reduce the risk of accidental damage and unwanted host access, but Docker containers are not a complete security boundary. Stronger isolation mechanisms may be considered after the MVP.
