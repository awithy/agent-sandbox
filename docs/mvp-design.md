# agent-sandbox MVP Design

> **Historical planning document:** this file records the original MVP design. Current product documentation lives in [`design.md`](design.md), [`configuration.md`](configuration.md), [`networking.md`](networking.md), [`security.md`](security.md), [`lifecycle.md`](lifecycle.md), and [`development.md`](development.md).

## 1. Overview

`agent-sandbox` is a host-side CLI that creates and manages isolated Docker-based environments for running the pi coding agent. The MVP targets a single Unix user running rootless Docker and supports both long-lived interactive sandboxes and one-off ephemeral runs.

The implementation should optimize for:

- practical host filesystem and secret isolation,
- deterministic configuration merging,
- auditable lifecycle and network behavior,
- persistent pi sessions and sandbox state,
- simple unattended operation, and
- a testable core with red-green TDD for non-trivial logic.

The CLI is responsible for resolving configuration, preparing state directories, copying pi credentials, generating runtime artifacts, invoking Docker, managing proxy/service sidecars, and collecting audit logs.

## 2. Implementation approach

### 2.1 Suggested stack

Use a small compiled or script-friendly host CLI. A good MVP choice is Python because it provides mature YAML, filesystem, subprocess, and test tooling with minimal setup.

Recommended project shape:

```text
agent_sandbox/
  __init__.py
  cli.py                 # argument parsing and command dispatch
  config.py              # config loading, validation, merge, effective config
  state.py               # state paths, metadata, retention
  docker.py              # Docker command generation/execution wrapper
  credentials.py         # pi credential copy/export behavior
  network.py             # HTTP proxy and non-HTTP service runtime planning
  lifecycle.py           # create/start/stop/rm/run orchestration
  audit.py               # event/log artifact writing
  images.py              # image selection/build planning
  sessions.py            # pi session lookup/listing
containers/
  Dockerfile.base
  entrypoint.sh
  tinyproxy.conf.tmpl
profiles/
  openai.yaml
  anthropic.yaml
  npm.yaml
  github.yaml
tests/
```

Simple shell entrypoints, Dockerfiles, and static profile/config files do not need their own unit tests unless they contain meaningful logic. Test the Python code that renders, validates, merges, and invokes them.

### 2.2 Red-green TDD policy

Use red-green TDD where behavior is non-trivial and stable enough to specify:

1. Write a failing test for the behavior.
2. Implement the smallest production change that passes.
3. Refactor while keeping tests green.

Apply TDD to:

- YAML loading and deterministic merge order,
- config validation and error messages,
- effective configuration rendering,
- Docker run argument generation,
- safe mount validation,
- pi credential copy path selection,
- state directory naming and metadata,
- retention/prune eligibility,
- proxy allowlist rendering,
- non-HTTP service plan generation,
- lifecycle orchestration with mocked Docker/subprocess calls,
- ephemeral run exit-code propagation.

Do not add tests merely to assert that static files exist, basic pass-through scripts run, or config examples parse unless those examples encode important product behavior.

## 3. Core architecture

### 3.1 Runtime components

Each sandbox/run consists of:

- a main pi container,
- a per-sandbox HTTP/HTTPS proxy container or process, initially Tinyproxy,
- optional explicit non-HTTP forwarding sidecars/processes,
- sandbox-specific state directories on the host,
- persistent workspace mounts configured by the user,
- audit artifacts written by the host CLI.

The main pi container should run as a non-root user and should not use privileged mode, host networking, host PID namespace, host user namespace sharing, or the Docker socket.

### 3.2 Host state layout

Default host state lives under `~/.local/share/agent-sandbox` and logs/config metadata under `~/.local/state/agent-sandbox`, with config defaults under `~/.config/agent-sandbox`.

Suggested layout:

```text
~/.local/share/agent-sandbox/
  sandboxes/<name>/
    credentials/          # copied pi auth/config material
    pi-sessions/          # persistent pi sessions
    home/                 # sandbox home overlay/state
    metadata.json
    effective-config.yaml
  runs/<run-id>/
    credentials/
    pi-sessions/
    metadata.json
    effective-config.yaml

~/.local/state/agent-sandbox/
  sandboxes/<name>/
    events.log
    container.log
    tmux.log
    proxy.log
    services.log
  runs/<run-id>/
    events.log
    command.log
    proxy.log
    services.log
```

`run-id` should include a timestamp and short random suffix to support concurrent ephemeral runs.

## 4. Configuration design

### 4.1 Config sources

Load configuration from:

1. built-in defaults,
2. optional host defaults: `~/.config/agent-sandbox/config.yaml`,
3. project config: `agent-sandbox.yaml`,
4. CLI flags.

Later sources override or extend earlier sources according to deterministic merge rules.

### 4.2 Merge rules

For each sandbox/run:

1. Start with global defaults.
2. Merge selected profiles in listed order.
3. Merge sandbox-specific or run-specific config.
4. Apply CLI overrides.

Recommended rules:

- scalars: later value replaces earlier value,
- maps: recursive merge,
- lists of primitives such as allowlists: append then de-duplicate preserving first occurrence,
- lists of named objects such as mounts/services: merge by `name` when available, otherwise append,
- sandbox-specific entries override profile entries with the same `name`.

The resolved result is persisted as `effective-config.yaml` before runtime resources start.

### 4.3 Example config shape

```yaml
retention:
  days: 30

profiles:
  default:
    http_allowlist:
      - api.openai.com
  github:
    http_allowlist:
      - github.com
      - api.github.com
      - codeload.github.com

sandboxes:
  dev:
    profiles: [default, github]
    image: agent-sandbox/base:latest
    mounts:
      - name: project
        source: .
        target: /workspace
        mode: rw
    env:
      PI_HOME: /home/agent/.pi
    credentials:
      mode: copy
    sessions:
      persist: true
```

## 5. Container and image design

### 5.1 Base image

The base image includes:

- Node.js,
- pi CLI,
- tmux,
- common certificates and shell utilities,
- non-root user, for example `agent`,
- entrypoint that starts tmux for interactive sandboxes or executes a command for ephemeral runs.

The image should not grant passwordless sudo to the active agent user by default.

### 5.2 Docker hardening flags

The Docker wrapper should generate flags equivalent to:

- `--user <agent-uid>:<agent-gid>` where practical,
- `--cap-drop=ALL`,
- `--security-opt=no-new-privileges`,
- no `--privileged`,
- no `--network host`,
- no host PID namespace,
- no Docker socket mount,
- explicit `--mount` entries only,
- per-sandbox Docker network.

If a required Docker feature is unavailable under rootless Docker, the CLI should fail with a clear diagnostic or degrade only when explicitly configured.

## 6. Filesystem and credential handling

### 6.1 Mount validation

Every mount must include source, target, and mode. The CLI should resolve relative sources against the project config directory and reject dangerous implicit mounts such as the host home directory unless explicitly configured.

Mounts are passed to Docker as `--mount type=bind,src=...,dst=...,readonly` for read-only mounts and equivalent read-write binds for workspace mounts.

### 6.2 pi credentials

At create/run preparation time, copy only configured pi credential/config paths into sandbox-specific state. The sandbox sees this copied directory as its pi config location. Mutations inside the sandbox affect the copy, not the host source.

Credential write-back is not enabled by default. If implemented for MVP, expose it as an explicit command such as:

```bash
agent-sandbox auth export NAME
```

Audit events should record that credential copying or export occurred, but should not log secret contents.

## 7. Network design

### 7.1 HTTP/HTTPS proxy

Each sandbox/run gets an effective HTTP/HTTPS allowlist from global config, profiles, sandbox config, and CLI flags. The CLI renders a Tinyproxy config from that allowlist and starts a proxy resource associated with the sandbox.

The main container receives proxy environment variables:

```text
HTTP_PROXY=http://<proxy-endpoint>:<port>
HTTPS_PROXY=http://<proxy-endpoint>:<port>
NO_PROXY=localhost,127.0.0.1
```

The effective allowlist and rendered proxy config path are recorded in the audit artifacts.

### 7.2 Non-HTTP services

Non-HTTP access is represented as named service rules:

```yaml
services:
  - name: dev-postgres
    host: 127.0.0.1
    port: 5432
    sandbox_endpoint: dev-postgres
    sandbox_port: 5432
    enabled: true
```

The MVP can implement this with narrow TCP forwarding sidecars or host processes attached only to the sandbox network. Broad network access should not be granted as a shortcut.

### 7.3 Sandbox network isolation

Create one Docker network per named sandbox or ephemeral run. Do not attach sandboxes to each other's networks. The main container should have access only to its own proxy and explicitly enabled service endpoints.

## 8. Lifecycle commands

Minimum CLI commands:

```bash
agent-sandbox init
agent-sandbox create NAME
agent-sandbox start NAME
agent-sandbox attach NAME
agent-sandbox stop NAME
agent-sandbox rm NAME
agent-sandbox list
agent-sandbox status NAME
agent-sandbox run [NAME|--profile PROFILE] -- COMMAND...
agent-sandbox logs NAME_OR_RUN
agent-sandbox sessions NAME_OR_RUN
agent-sandbox auth export NAME
agent-sandbox prune
```

### 8.1 Interactive lifecycle

`create NAME`:

- resolve config,
- create state/log directories,
- copy pi credentials,
- persist effective config,
- create Docker network/proxy config metadata.

`start NAME`:

- start proxy/service resources,
- start main container if not running,
- start or attach tmux session inside container,
- write lifecycle events.

`attach NAME`:

- execute `docker exec -it <container> tmux attach -t <session>` or equivalent.

`stop NAME`:

- stop main container and sidecars,
- preserve state and sessions.

`rm NAME`:

- remove runtime resources,
- optionally remove retained state when explicitly requested.

### 8.2 Ephemeral lifecycle

`run ... -- COMMAND...`:

- allocate run id,
- resolve effective config,
- create isolated state/log directories,
- copy credentials,
- start proxy/services,
- run command in main container,
- stream and capture output,
- collect logs and session artifacts,
- stop/remove runtime resources,
- record exit status,
- return the command exit status.

## 9. Audit, logs, and retention

Write append-only event logs for lifecycle actions with timestamps, sandbox/run id, action, status, and high-level details. Persist:

- `effective-config.yaml`,
- lifecycle event log,
- Docker/container logs,
- tmux output logs for interactive mode where practical,
- pi session files,
- proxy logs,
- non-HTTP service logs when available,
- ephemeral command and exit status.

Document that logs and sessions may contain secrets. Avoid logging environment values or credential file contents.

`agent-sandbox prune` removes artifacts older than the effective retention policy, defaulting to 30 days. Metadata should include creation time and retention days so prune can operate without reconstructing old config.

## 10. Testing strategy

Use `pytest` or the equivalent test runner for the selected language.

High-value red-green tests:

- config source precedence and profile merge order,
- allowlist de-duplication and effective config persistence,
- mount path resolution and validation failures,
- Docker command generation excludes forbidden flags,
- proxy config rendering includes only effective allowlist entries,
- state paths are unique for concurrent ephemeral runs,
- credential copy does not mutate host source,
- lifecycle orchestration calls Docker/proxy steps in order using fakes,
- ephemeral run returns the child command exit code,
- prune removes only eligible artifacts.

Integration tests can be added behind an opt-in marker because they require Docker. Unit tests should not require Docker.

## 11. MVP delivery phases

1. **CLI skeleton and state layout**: init, config discovery, basic state paths.
2. **Config engine**: YAML load, profiles, merge, validation, effective config output.
3. **Image and Docker planner**: base Dockerfile, hardened Docker command generation.
4. **Credential/session persistence**: copied pi config and persistent session mounts.
5. **Interactive lifecycle**: create/start/attach/stop/list/status with tmux.
6. **Network controls**: Tinyproxy allowlist and explicit service rules.
7. **Ephemeral runs**: isolated run ids, command execution, exit status propagation.
8. **Audit and retention**: logs, metadata, sessions lookup, prune.
9. **Provider/dev profiles**: OpenAI, Anthropic, npm, GitHub defaults.

Each phase should introduce tests before implementation for the core logic it adds, while leaving static scripts and generated config templates covered by the code that renders or invokes them.

## 12. Open decisions

- Exact pi credential source paths and whether they vary by pi version.
- Whether Tinyproxy runs as a sidecar container or host process.
- The first implementation mechanism for non-HTTP TCP forwarding.
- Whether base environment customization is implemented as generated Dockerfiles, selected prebuilt images, or both.
- Exact packaging format for installing the host CLI.
