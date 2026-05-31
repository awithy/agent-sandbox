# agent-sandbox architecture

`agent-sandbox` is a host-side Python CLI that prepares retained state and then uses Docker to run the pi coding agent in isolated named sandboxes or one-off runs. The implementation is intentionally split so validation and command planning can be tested without Docker.

## Runtime model

The host CLI performs these responsibilities before any runtime resource starts:

1. load and merge configuration;
2. validate mounts, credentials, sessions, services, and network policy;
3. create per-instance data/log directories and `metadata.json`;
4. copy configured pi credentials into retained state;
5. write `effective-config.yaml` and network artifacts.

Docker resources are then started from deterministic plans. The main container runs as the non-root `agent` user from `containers/Dockerfile.base`, drops Linux capabilities, sets `no-new-privileges`, and receives only explicit mounts.

## Important modules

- `agent_sandbox/cli.py` parses commands and delegates to lifecycle functions.
- `agent_sandbox/config.py` loads, merges, normalizes, and validates configuration.
- `agent_sandbox/state.py` owns default roots, instance paths, metadata, and prune candidate scanning.
- `agent_sandbox/docker.py` renders Docker commands and resource names.
- `agent_sandbox/network.py` renders HTTP proxy policy and plans proxy/service sidecars.
- `agent_sandbox/credentials.py` copies and exports credential directories.
- `agent_sandbox/lifecycle.py` orchestrates create/start/stop/rm/run/prune flows.
- `agent_sandbox/audit.py` appends parseable events and locates retained artifacts.

## State layout

Default roots are:

- config: `~/.config/agent-sandbox/`
- data: `~/.local/share/agent-sandbox/`
- logs/state: `~/.local/state/agent-sandbox/`

Named sandboxes use `sandboxes/NAME`; ephemeral runs use `runs/TIMESTAMP-SUFFIX`. Each instance stores metadata, effective config, copied credentials, pi sessions, network artifacts, and log/event artifacts under those roots.

## Network topology

AS-1 uses two Docker networks when egress is needed:

- `agent-sandbox-<kind>-<id>-internal` is created with Docker `--internal` and is the only network attached to the main container.
- `agent-sandbox-<kind>-<id>-egress` is attached only to proxy and explicit service sidecars.

The proxy sidecar is reachable inside the internal network by the stable `proxy` alias. The main container receives proxy environment variables when HTTP(S) mode is `allowlist` or `open`; it receives none when mode is `none`.

See [networking.md](networking.md) for the user-facing policy model and [security.md](security.md) for threat-model limits.
