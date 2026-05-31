# agent-sandbox

`agent-sandbox` runs the pi coding agent in Docker-based local sandboxes with retained sessions, copied credentials, auditable logs, and AS-1 proxy-controlled network egress.

It targets a single host user with rootless Docker. It reduces accidental host damage and unwanted egress, but Docker is not a perfect security boundary. Treat retained logs, effective configs, command output, and pi session files as sensitive.

## Quick start

```bash
python -m pip install -e .
agent-sandbox init
docker build -f containers/Dockerfile.base -t agent-sandbox/base:latest containers
```

Create `agent-sandbox.yaml` in a project:

<!-- agent-sandbox-config: quickstart -->
```yaml
image: agent-sandbox/base:latest

credentials:
  mode: none

network:
  http:
    mode: allowlist
    deny_private: true

sandboxes:
  dev:
    profiles: [github]
    mounts:
      - name: project
        source: .
        target: /workspace
        mode: rw

runs:
  review:
    profiles: [github]
    mounts:
      - name: project-readonly
        source: .
        target: /workspace
        mode: ro
```

Run an interactive sandbox:

```bash
agent-sandbox create dev
agent-sandbox start dev
agent-sandbox attach dev
agent-sandbox stop dev
```

Run a one-off command; the `agent-sandbox run` exit code is the child command exit code:

```bash
agent-sandbox run review -- pi -p "Review this workspace"
```

## Common commands

```bash
agent-sandbox list
agent-sandbox status dev
agent-sandbox logs dev
agent-sandbox sessions dev
agent-sandbox rm dev
agent-sandbox prune --dry-run
agent-sandbox prune
```

Use `agent-sandbox rm dev --delete-state` only when you also want retained credentials, sessions, logs, and metadata removed.

## Network posture

The main container is attached only to an internal Docker network. HTTP(S) access is through a per-instance proxy:

- `network.http.mode: allowlist` permits only configured domains.
- `network.http.mode: open` (or the bundled `public-http` profile) permits public HTTP(S) through the proxy while denying private/local destinations by default.
- `network.http.mode: none` disables the HTTP proxy.

Arbitrary raw TCP/UDP internet egress from the main container is not supported. Use explicit named service sidecars for narrow non-HTTP access.

## More documentation

- [Architecture](docs/design.md)
- [Configuration reference](docs/configuration.md)
- [Networking and egress policy](docs/networking.md)
- [Security model](docs/security.md)
- [Lifecycle commands](docs/lifecycle.md)
- [Development and testing](docs/development.md)

Safe examples:

- [`examples/agent-sandbox.yaml`](examples/agent-sandbox.yaml)
- [`examples/internet-workspace/`](examples/internet-workspace/)

Historical planning docs remain in [`docs/mvp-design.md`](docs/mvp-design.md) and [`docs/mvp-specs.md`](docs/mvp-specs.md).

## License

MIT. See [`LICENSE`](LICENSE).
