# agent-sandbox

`agent-sandbox` is a local CLI for running the [pi coding agent](https://github.com/earendil-works/pi) in isolated Docker-based environments. It supports persistent interactive sandboxes and one-off ephemeral runs with copied pi credentials, retained session history, controlled network egress, and auditable artifacts.

The MVP targets a single host user with rootless Docker. It reduces accidental host damage and unwanted access, but Docker containers are not a complete security boundary against a determined adversary.

> **Sensitive artifacts:** retained logs, command output, effective configs, and pi session files may contain prompts, secrets, or service responses. The CLI avoids intentionally writing credential contents or raw environment values to audit events, but treat `~/.local/share/agent-sandbox` and `~/.local/state/agent-sandbox` as sensitive.

## Install and prepare

```bash
python -m pip install -e .
agent-sandbox init
```

Default host paths:

- config: `~/.config/agent-sandbox/`
- persistent data: `~/.local/share/agent-sandbox/`
- logs/state: `~/.local/state/agent-sandbox/`

Build the default base image before running Docker-backed commands:

```bash
docker build -f containers/Dockerfile.base -t agent-sandbox/base:latest containers
```

## Rootless Docker assumptions

The MVP expects a working rootless Docker daemon and Docker CLI. Check common diagnostics with:

```bash
docker info
docker info --format '{{json .SecurityOptions}}'
docker run --rm hello-world
```

`agent-sandbox` does not use privileged containers, host networking/PID namespaces, broad host mounts, or Docker socket mounts. Generated main-container plans include dropped capabilities and `no-new-privileges`.

## Configuration

Configuration is YAML. Sources are merged in this order:

1. built-in defaults and bundled profile definitions,
2. `~/.config/agent-sandbox/config.yaml`,
3. project `agent-sandbox.yaml`,
4. CLI flags such as repeated `agent-sandbox run --profile PROFILE`.

Built-in optional profiles are available for `openai`, `anthropic`, `npm`, and `github`; they are only applied when explicitly selected.

Minimal project config:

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
  review:
    profiles: [anthropic]
    mounts:
      - name: project-readonly
        source: .
        target: /workspace
        mode: ro
```

See [`examples/agent-sandbox.yaml`](examples/agent-sandbox.yaml) for a fuller safe example with profiles, mounts, credentials, sessions, and service rules. For AS-1 public-HTTP(S)-through-proxy manual testing, see [`examples/internet-workspace/`](examples/internet-workspace/).

## Lifecycle commands

### Interactive sandbox

```bash
agent-sandbox create dev
agent-sandbox start dev
agent-sandbox attach dev
agent-sandbox status dev
agent-sandbox stop dev
```

`create` resolves and validates config, creates state directories, copies configured pi credentials, writes `effective-config.yaml`, and renders network artifacts. `start` launches the per-sandbox Docker network, Tinyproxy sidecar, optional service sidecars, and the main tmux container. `stop` removes runtime resources while preserving credentials, sessions, logs, and metadata.

Remove runtime resources:

```bash
agent-sandbox rm dev
```

Delete retained state as well only when intended:

```bash
agent-sandbox rm dev --delete-state
```

List retained named sandboxes:

```bash
agent-sandbox list
```

### Ephemeral run

```bash
agent-sandbox run review -- pi -p "Review recent changes and summarize risks"
agent-sandbox run --profile openai -- python -c 'print("hello")'
```

The exit code from `agent-sandbox run` is the child command exit code. Runtime resources are cleaned up afterward; metadata, `effective-config.yaml`, `events.log`, `command.log`, and `exit-status.json` are retained according to policy.

### Logs and sessions

```bash
agent-sandbox logs dev
agent-sandbox sessions dev
agent-sandbox logs 20260526T120000Z-a1b2c3
agent-sandbox sessions 20260526T120000Z-a1b2c3
```

These commands locate retained artifacts for a sandbox name or run ID.

### Credentials

By default, pi credentials are copied into per-instance state from common host locations (`~/.config/pi`, `~/.pi`) when present. Configure `credentials.sources` to use explicit paths. Host credential sources are not live-mounted and are not modified by sandbox activity.

Credential write-back is explicit and requires `credentials.export_destination` in the effective config:

```bash
agent-sandbox auth export dev
```

### Retention and prune

Default retention is 30 days. Each sandbox/run stores its creation time and retention days in metadata so old artifacts can be pruned without reconstructing old config.

```bash
agent-sandbox prune --dry-run
agent-sandbox prune
```

Prune is conservative: it skips malformed/missing metadata and running named sandboxes.

## Mounts and network controls

Mounts must declare `source`, `target`, and `mode` (`ro` or `rw`). Relative sources resolve relative to the project `agent-sandbox.yaml`. The validator rejects missing paths, filesystem root, Docker socket mounts, and host home mounts unless explicitly opted in with `allow_home: true`.

HTTP/HTTPS egress uses a per-sandbox/per-run proxy. `network.http.mode: allowlist` permits only configured domains; `network.http.mode: open` permits public HTTP(S) through the proxy while denying private/local destinations by default; `network.http.mode: none` disables the HTTP proxy. Arbitrary raw TCP/UDP internet egress from the main container is not supported. Non-HTTP services are explicit named TCP forwarding sidecars; no host networking is used.

## Development and tests

Run unit tests without Docker:

```bash
pytest
```

Run opt-in Docker integration tests on a suitable rootless Docker host:

```bash
AGENT_SANDBOX_RUN_DOCKER_TESTS=1 pytest -m integration
```

Useful design references:

- [`docs/mvp-design.md`](docs/mvp-design.md)
- [`docs/mvp-specs.md`](docs/mvp-specs.md)

## License

MIT. See [`LICENSE`](LICENSE).
