# Configuration reference

Configuration is YAML. Missing config files are treated as empty fragments, but an existing file must have a mapping at the document root.

## Source order and merge rules

Effective config is resolved in this order:

1. built-in defaults and bundled profile definitions;
2. host config at `~/.config/agent-sandbox/config.yaml`;
3. project config at `agent-sandbox.yaml` in the current project;
4. CLI overrides, including repeated `agent-sandbox run --profile PROFILE`.

Merge behavior is deterministic:

- scalars replace earlier values;
- maps merge recursively;
- primitive lists append and de-duplicate while preserving first occurrence;
- lists of objects with `name` merge by that name;
- sandbox/run entries override profile entries with the same `name`.

Every `create` and `run` writes the normalized `effective-config.yaml` before Docker resources start.

## Top-level keys

Common keys:

- `image`: Docker image for the main container. Default is the bundled base image name.
- `retention.days`: non-negative integer; default is `30`.
- `profiles`: project-local reusable profile definitions.
- `sandboxes`: named interactive sandbox definitions.
- `runs`: named ephemeral run definitions.
- `mounts`: explicit host bind mounts; usually set per sandbox/run.
- `env`: scalar environment values for the main container. Do not place secrets here unless you accept that effective config and sessions may retain them.
- `credentials`: pi credential copy/export settings.
- `sessions`: pi session persistence settings.
- `network`: HTTP(S) proxy policy.
- `services`: explicit non-HTTP TCP service forwarding rules.
- `http_allowlist`: legacy and still-supported HTTP(S) domain allowlist. It implies `network.http.mode: allowlist` when mode is omitted.

## Profiles

Bundled optional profiles are `openai`, `anthropic`, `npm`, `github`, and `public-http`. Profiles are never applied implicitly; select them per sandbox/run or with `agent-sandbox run --profile`.

`public-http` sets `network.http.mode: open` with private/local destination denial enabled. Do not combine it with provider/package allowlist profiles or any non-empty `http_allowlist`; use direct `network.http.mode: open` config instead when you need to override details.

Project-local profiles live under top-level `profiles`:

```yaml
profiles:
  docs-only:
    http_allowlist:
      - docs.python.org
      - pypi.org
```

## Mounts

Each mount requires `source`, `target`, and `mode` (`ro` or `rw`). Relative sources resolve relative to the project `agent-sandbox.yaml`, not the shell working directory. The validator rejects missing paths, filesystem root, Docker socket mounts, and the host home directory unless that mount explicitly sets `allow_home: true`.

## Credentials and sessions

Credentials default to copy mode. Sources are copied into per-instance state and then mounted into the container, so sandbox mutations do not alter host sources. Set `credentials.mode: none` for samples or workflows that do not need pi credentials.

`auth export NAME` is the explicit write-back path and requires `credentials.export_destination` in the effective config.

## HTTP(S) policy

`network.http.mode` supports:

- `allowlist`: only domains in `http_allowlist` are allowed through the proxy;
- `open`: public HTTP(S) is allowed through the proxy while private/local destinations are denied by default;
- `none`: no HTTP proxy sidecar and no proxy environment variables.

`network.http.deny_private` defaults to `true`. Do not combine non-empty `http_allowlist` with `open` or `none`.

## Safe project config example

<!-- agent-sandbox-config: safe-project -->
```yaml
image: agent-sandbox/base:latest

retention:
  days: 30

credentials:
  mode: none

network:
  http:
    mode: allowlist
    deny_private: true

profiles:
  docs-only:
    http_allowlist:
      - docs.python.org
      - pypi.org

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
    profiles: [docs-only]
    mounts:
      - name: project-readonly
        source: .
        target: /workspace
        mode: ro
```

Use the named sandbox with:

```bash
agent-sandbox create dev
agent-sandbox start dev
agent-sandbox attach dev
```
