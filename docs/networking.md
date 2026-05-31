# Networking and egress policy

AS-1 enforces proxy-only HTTP(S) egress for the main container. The main container is attached only to a Docker internal network. Resources that need egress, such as the HTTP proxy or explicit TCP service sidecars, are dual-homed onto a separate egress network.

This means “open internet” in agent-sandbox means public HTTP(S) through the managed proxy. It does not mean arbitrary raw TCP/UDP egress from the main container.

## HTTP(S) modes

### `allowlist`

`allowlist` is deny-by-default. Only domains contributed by defaults, selected profiles, project config, sandbox/run config, or CLI profile flags are rendered into the proxy policy.

```yaml
network:
  http:
    mode: allowlist
    deny_private: true
http_allowlist:
  - api.openai.com
  - github.com
```

### `open`

`open` permits public HTTP(S) through the proxy. With `deny_private: true` (the default), the Squid policy denies private, loopback, link-local, multicast, and reserved IPv4/IPv6 destination ranges after destination resolution.

Do not use `open` to model arbitrary non-HTTP access; add explicit `services` rules for narrow TCP exceptions.

### `none`

`none` disables the HTTP proxy sidecar and proxy environment variables. The main container remains on the internal network, so this is appropriate for fully offline workflows or workflows that only use explicit service sidecars.

## Migration and compatibility

Existing configs that only set `http_allowlist` continue to resolve as `network.http.mode: allowlist`. Existing named sandboxes should be recreated or restarted so fresh network artifacts are written with the AS-1 internal/egress topology. Cleanup paths also attempt best-effort removal of the older single-network resource name used before AS-1.

If you intentionally want public HTTP(S), add `network.http.mode: open` explicitly or select the bundled `public-http` profile. If you want no HTTP(S), add `network.http.mode: none` explicitly and remove any `http_allowlist` entries. Do not combine `public-http` with allowlist profiles such as `github`, `openai`, `anthropic`, or `npm`.

## Proxy environment

When HTTP mode is `allowlist` or `open`, the main container receives:

- `HTTP_PROXY` / `http_proxy`
- `HTTPS_PROXY` / `https_proxy`
- `NO_PROXY` / `no_proxy` for localhost-only bypasses

Do not rely on unsetting these variables as a normal workflow. Direct bypass attempts should fail because the main container has no egress-capable Docker network attachment.

## Explicit non-HTTP services

Non-HTTP services are named TCP forwarding sidecars. Each enabled rule exposes one configured internal alias/port and forwards to one target host/port from the sidecar. This allows deliberate exceptions, including private/LAN destinations, without granting the main container broad network access.

```yaml
services:
  - name: local-postgres
    enabled: true
    host: host.docker.internal
    port: 5432
    sandbox_endpoint: postgres.internal
    sandbox_port: 5432
```

## Open public HTTP(S) sample

<!-- agent-sandbox-config: open-public-http -->
```yaml
image: agent-sandbox/base:latest

credentials:
  mode: none

network:
  http:
    mode: open
    deny_private: true

sandboxes:
  web:
    mounts:
      - name: workspace
        source: ./workspace
        target: /workspace
        mode: rw

runs:
  web-check:
    mounts:
      - name: workspace
        source: ./workspace
        target: /workspace
        mode: rw
```

Expected manual checks inside an attached sandbox:

```bash
curl -I https://example.com              # proxied public HTTP(S), should succeed
curl --noproxy '*' -I https://example.com # direct bypass, should fail
curl -I http://192.168.1.1               # private/LAN destination, denied by proxy by default
```

See also [`examples/internet-workspace/`](../examples/internet-workspace/).
