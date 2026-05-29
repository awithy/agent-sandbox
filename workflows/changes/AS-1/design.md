# AS-1 Design: Enforced Proxy-Only Network Egress

## Status

Draft design for a post-MVP hardening change.

## Summary

The current MVP creates one per-sandbox Docker bridge network and starts the main agent container, HTTP(S) proxy sidecar, and explicit TCP service sidecars on that same network. The main container receives `HTTP_PROXY` and `HTTPS_PROXY`, but Docker still gives it direct L3 egress through the bridge network. A process can bypass policy by ignoring or unsetting proxy environment variables.

AS-1 changes the runtime topology so the main agent container is attached only to a per-instance **internal** Docker network. It has no direct internet/LAN route. HTTP(S) access is possible only through a dual-homed application proxy sidecar. Explicit non-HTTP access is possible only through dual-homed service-forwarding sidecars.

This makes the intended claim true at the Docker network layer:

- the main container can reach only same-instance internal sidecars,
- HTTP(S) egress must go through the proxy,
- non-HTTP egress must go through explicit service sidecars,
- direct arbitrary TCP/UDP from the main container to internet or LAN is blocked by lack of route.

For a “full outbound internet” development profile, AS-1 should mean **full HTTP/HTTPS internet via the proxy**, not arbitrary raw network access. Local/private network destinations remain denied unless an explicit service rule opts into one target.

## Goals

1. Prevent proxy bypass from the main agent container.
2. Preserve per-sandbox/per-run network isolation.
3. Support two HTTP(S) policies:
   - allowlisted destinations, existing default behavior;
   - open public internet HTTP(S), while still denying private/local CIDRs.
4. Preserve explicit narrow non-HTTP service rules.
5. Keep unit-testable Docker/network planning; Docker integration tests stay opt-in.
6. Avoid privileged containers, host networking, Docker socket mounts, and broad host access.
7. Produce auditable network artifacts that show actual topology and policy.

## Non-goals

- Perfect containment against Docker/container escape vulnerabilities.
- Transparent interception of arbitrary application traffic.
- Arbitrary non-HTTP internet egress from the main container.
- A VPN-like or firewall appliance requiring privileged Docker capabilities.
- Multi-user policy enforcement.

## Current behavior and gap

Current network resources are roughly:

```text
agent-sandbox-<kind>-<id> bridge network
  ├─ main container
  ├─ tinyproxy sidecar
  └─ optional socat service sidecars
```

The main container gets:

```text
HTTP_PROXY=http://<proxy-container>:8888
HTTPS_PROXY=http://<proxy-container>:8888
NO_PROXY=localhost,127.0.0.1
```

This is useful for proxy-aware tools, but it is not enforcement. Examples of bypasses:

```bash
unset HTTP_PROXY HTTPS_PROXY
curl --noproxy '*' https://example.com
python - <<'PY'
import socket
socket.create_connection(('1.1.1.1', 443), timeout=3)
PY
```

Because the bridge network is non-internal, Docker NAT allows direct outbound connectivity.

## Proposed architecture

Each sandbox/run gets two Docker networks:

1. **Internal network**: `--internal`, per instance. Main container is attached only here.
2. **Egress network**: normal bridge, per instance. Only egress-capable sidecars attach here.

Topology:

```text
                       public internet
                             ▲
                             │
                  per-instance egress network
                             │
       ┌─────────────────────┴──────────────────────┐
       │                                            │
  HTTP(S) proxy sidecar                  explicit TCP service sidecar(s)
       │                                            │
       └─────────────────────┬──────────────────────┘
                             │
                  per-instance internal network
                             │
                      main agent container
```

Main container:

- connected only to the internal network;
- no Docker default route to internet/LAN;
- can resolve/reach proxy and service sidecars by Docker DNS aliases;
- cannot directly reach public or private IPs.

Proxy sidecar:

- connected to internal network with a stable alias, e.g. `proxy`;
- connected to egress network for outbound HTTP(S);
- enforces HTTP(S) policy and private CIDR deny rules.

Service sidecars:

- connected to internal network with configured aliases, e.g. `postgres.internal`;
- connected to egress network;
- run one narrow TCP forwarding command per enabled service rule.

## Why Docker `--internal` is the key change

A user-defined bridge network created with `docker network create --internal` does not provide external connectivity for attached containers. Containers on that network can talk to each other, but Docker does not provide NAT/default external routing for them.

This means policy does not depend on applications honoring environment variables. If an agent unsets `HTTP_PROXY` and tries a direct TCP connection, it has no usable route unless a sidecar explicitly exposes that path on the internal network.

## HTTP(S) proxy implementation

### Requirement beyond Tinyproxy

Tinyproxy can enforce a destination allowlist by URL/host filters, but it is weak for “open public internet except private/local networks” because it does not provide robust destination CIDR ACLs after DNS resolution.

AS-1 should use a proxy that can enforce both:

- host/domain allowlists or open HTTP(S), and
- destination IP/CIDR denies for private/local/link-local ranges.

Recommended AS-1 proxy engine: **Squid**.

Squid supports ACLs such as:

```text
acl private_dst dst 0.0.0.0/8
acl private_dst dst 10.0.0.0/8
acl private_dst dst 100.64.0.0/10
acl private_dst dst 127.0.0.0/8
acl private_dst dst 169.254.0.0/16
acl private_dst dst 172.16.0.0/12
acl private_dst dst 192.168.0.0/16
acl private_dst dst 224.0.0.0/4
acl private_dst dst 240.0.0.0/4
acl private6_dst dst ::1/128
acl private6_dst dst fc00::/7
acl private6_dst dst fe80::/10
http_access deny private_dst
http_access deny private6_dst
```

Then either:

```text
# allowlist mode
acl allowed_domains dstdomain .github.com github.com api.openai.com
http_access allow allowed_domains
http_access deny all
```

or:

```text
# open HTTP(S) public internet mode
http_access allow all
```

with `deny private_dst` rules placed before allow rules.

### HTTP(S) policy model

Add a normalized network config section while preserving existing `http_allowlist` compatibility:

```yaml
network:
  http:
    mode: allowlist        # allowlist | open | none
    deny_private: true     # default true
    proxy_image: agent-sandbox/squid-proxy:latest
```

Compatibility mapping:

- existing `http_allowlist` non-empty + no `network.http.mode` => `allowlist`;
- existing `http_allowlist` empty + no `network.http.mode` => `allowlist` with no allowed destinations, i.e. deny HTTP(S);
- `network.http.mode: open` => allow public HTTP(S) through proxy, deny private/local destinations;
- `network.http.mode: none` => do not start HTTP proxy and do not set proxy env.

For safer MVP evolution, default should remain deny-by-default unless profiles/config opt into access.

### Full outbound internet clarification

“Full outbound internet” should be documented as:

> Full public HTTP/HTTPS access through the proxy, with private/local/link-local networks denied, and no arbitrary raw TCP/UDP from the main container.

If users need non-HTTP access, they must add explicit service rules.

## Non-HTTP service rules

Existing service rules remain the correct model, but service sidecars become dual-homed:

```yaml
services:
  - name: dev-postgres
    host: 192.0.2.10
    port: 5432
    sandbox_endpoint: postgres.internal
    sandbox_port: 5432
    enabled: true
```

Runtime behavior:

```text
main -> postgres.internal:5432 on internal network
service sidecar -> 192.0.2.10:5432 on egress network
```

This preserves narrow access. A service rule is an explicit exception and may target private/LAN addresses when the user configured it. Audit artifacts must record the service name, sandbox endpoint, target host, target port, and enabled state.

## Docker planning changes

### Resource names

Current `network_name(kind, identifier)` returns one name. Add role-aware names:

```text
agent-sandbox-<kind>-<id>-internal
agent-sandbox-<kind>-<id>-egress
```

For migration compatibility, old one-network names can be removed during `rm`/cleanup if present.

### Docker network creation

Add support for internal networks:

```python
network_create_args(name, *, internal=False)
```

Expected CLI:

```bash
docker network create --driver bridge --internal agent-sandbox-sandbox-dev-internal
docker network create --driver bridge agent-sandbox-sandbox-dev-egress
```

### Connecting dual-homed sidecars

Docker create/run attaches a container to one network. Attach a second network after container creation:

```bash
docker create --network <internal> --network-alias proxy ... <proxy-image>
docker network connect <egress> <proxy-container>
docker start <proxy-container>
```

Service sidecars follow the same sequence.

Main container is created/run only on `<internal>` and is never connected to `<egress>`.

### Planner model

Extend or add models:

```python
@dataclass(frozen=True)
class DockerNetworkPlan:
    name: str
    internal: bool

@dataclass(frozen=True)
class DockerNetworkAttachment:
    network: str
    aliases: tuple[str, ...] = ()

@dataclass(frozen=True)
class DockerRunPlan:
    primary_network: str
    primary_network_aliases: tuple[str, ...]
    extra_networks: tuple[DockerNetworkAttachment, ...]
```

For simpler implementation, keep `DockerRunPlan.network` as the primary network and add lifecycle-level `network_connect` calls for sidecars only.

## Lifecycle orchestration

### Prepare/create

`create NAME` and `run` preparation should write network artifacts describing:

- internal network name;
- egress network name, if any;
- proxy image and policy;
- HTTP mode;
- deny-private setting;
- allowlist entries;
- service sidecar plans.

### Start named sandbox

Order:

1. create internal network with `--internal`;
2. create egress network if HTTP proxy or service sidecars need egress;
3. create proxy on internal network with alias `proxy`;
4. connect proxy to egress network;
5. start proxy;
6. create service sidecars on internal network with configured aliases;
7. connect service sidecars to egress network;
8. start service sidecars;
9. create main container on internal network only;
10. start main container.

If any step fails, emit a failed audit event and leave enough state for `stop`/`rm` to clean up idempotently.

### Ephemeral run

Same topology. The main ephemeral container is run on the internal network only. Cleanup removes main, sidecars, egress network, and internal network in `finally`.

### Stop/remove

Remove containers before networks:

1. remove/stop main;
2. remove service sidecars;
3. remove proxy;
4. remove egress network;
5. remove internal network;
6. best-effort cleanup legacy one-network name.

## Environment variables

For HTTP modes `allowlist` and `open`:

```text
HTTP_PROXY=http://proxy:8888
HTTPS_PROXY=http://proxy:8888
NO_PROXY=localhost,127.0.0.1
```

Do not include broad internal domains or Docker network ranges in `NO_PROXY`; doing so encourages bypass. Explicit services should be reached directly by their configured `sandbox_endpoint`, but the main container has no route beyond the internal network.

Consider adding lowercase variants for compatibility:

```text
http_proxy=http://proxy:8888
https_proxy=http://proxy:8888
no_proxy=localhost,127.0.0.1
```

## Sample config for first manual test

```yaml
image: agent-sandbox/base:latest

credentials:
  mode: copy

sessions:
  persist: true

network:
  http:
    mode: open
    deny_private: true

sandboxes:
  agent:
    mounts:
      - name: workspace
        source: ./workspace
        target: /workspace
        mode: rw
```

This should provide:

- `/workspace` as the only project mount;
- public HTTP/HTTPS via proxy;
- no direct raw internet access from the main container;
- no local/LAN HTTP(S) access through the proxy;
- no non-HTTP access unless services are added.

## Security considerations

### DNS and private-IP blocking

For HTTP(S) proxy traffic, the proxy must enforce private CIDR deny rules after resolving names. This prevents an allowed hostname or open mode from reaching `10.0.0.0/8`, `192.168.0.0/16`, the Docker bridge gateway, or link-local metadata endpoints.

Main-container direct DNS may still ask Docker’s embedded DNS to resolve names. This is a possible metadata leak but not a direct data egress route. Future work can evaluate DNS policy if needed.

### IPv6

If Docker IPv6 is enabled, proxy deny rules must include IPv6 loopback, unique local, and link-local ranges. Integration tests should run with IPv4 at minimum and inspect generated config for IPv6 denies.

### Sidecar compromise

A compromised proxy or service sidecar has egress-network access. The sidecar images should be minimal, non-root where practical, and hardened with the same `--cap-drop=ALL` and `no-new-privileges` flags. Main-container compromise should not automatically grant egress-network membership.

### Rootless Docker compatibility

This design intentionally avoids host firewall configuration, container `NET_ADMIN`, privileged containers, and host networking. It relies on standard user-defined Docker bridge networks, `--internal`, and `docker network connect`, which are expected to work with rootless Docker. If a rootless backend cannot support `--internal`, AS-1 should fail closed with a clear diagnostic.

## Tests

### Unit tests

Add tests for:

- internal and egress network name generation;
- `docker network create --internal` args;
- proxy/service sidecars planned on internal primary network with egress attachments;
- main container planned on internal network only;
- proxy environment uses stable internal alias, e.g. `proxy`, not container name tied to egress network;
- network artifact JSON includes both network names and HTTP policy;
- `network.http.mode: open` renders proxy config that allows public HTTP(S) but denies private CIDRs;
- `network.http.mode: allowlist` renders allowlist rules and private CIDR denies;
- `network.http.mode: none` does not plan an HTTP proxy;
- lifecycle fake Docker call order: create internal, create egress, create/connect/start proxy, create/connect/start services, create/start main;
- cleanup removes both networks and legacy network name best-effort.

### Integration tests, opt-in

Behind `AGENT_SANDBOX_RUN_DOCKER_TESTS=1`:

1. Start a sandbox/run with `network.http.mode: open`.
2. Inside main container, verify direct bypass fails:

   ```bash
   env -u HTTP_PROXY -u HTTPS_PROXY curl --noproxy '*' --max-time 5 https://example.com
   ```

   Expected: non-zero due to no route/timeout.

3. Verify proxied public HTTP(S) works:

   ```bash
   curl --max-time 10 https://example.com
   ```

4. Verify private/LAN target through proxy is denied. Use a deterministic private address or a test HTTP server on the host/bridge if available. Expected HTTP proxy denial or connection failure.
5. Inspect Docker networks:
   - main is attached only to `*-internal`;
   - proxy is attached to both `*-internal` and `*-egress`;
   - internal network has `Internal: true`.
6. Verify explicit service sidecar behavior with a local test TCP server only when configured.

## Migration and compatibility

- Existing state directories and effective configs remain readable.
- Existing single-network resource names may be present from pre-AS-1 runs. `stop` and `rm` should attempt best-effort removal of both new names and the legacy network name.
- Existing `http_allowlist` config remains valid.
- The default posture becomes stricter in practice because direct egress from the main container is removed. This matches the documented MVP intent but may break workflows that accidentally depended on bypassing the proxy.
- Documentation and examples must explicitly distinguish:
  - public HTTP(S) open mode through proxy;
  - allowlisted HTTP(S) through proxy;
  - explicit non-HTTP services;
  - unsupported arbitrary raw internet egress.

## Implementation plan

1. Add network naming/planning primitives for internal and egress networks.
2. Add Docker support for `network create --internal` and `network connect`.
3. Introduce HTTP policy model and validation.
4. Add Squid proxy template/image assets or select a known Squid image with rendered config mount.
5. Render Squid config for allowlist/open/none modes with private CIDR deny rules.
6. Update network resource planner to produce dual-network proxy and service plans.
7. Update lifecycle start/run/stop/rm orchestration order.
8. Update audit artifacts to include topology and HTTP policy.
9. Add unit tests for planning, rendering, lifecycle order, and compatibility.
10. Add opt-in Docker integration tests for bypass failure and proxied success.
11. Update README and examples, including the sample “public HTTP(S), no LAN” workflow.

## Open questions

1. Should AS-1 replace Tinyproxy entirely with Squid, or support both engines with Squid required for `network.http.mode: open` plus `deny_private`?
2. Should `network.http.mode: open` live in built-in profiles, e.g. `public-internet`, or require explicit per-project config?
3. Should explicit service rules default-deny private targets unless `allow_private: true`, or is the service rule itself sufficient explicit opt-in?
4. Should the main container be prevented from issuing external DNS lookups to Docker embedded DNS, or is lack of route sufficient for AS-1?
5. Which Squid image should be used/published for rootless compatibility and non-root operation?

## Acceptance criteria

AS-1 is complete when:

- unit tests prove the main container is never attached to an egress-capable Docker network;
- unit tests prove sidecars that require egress are dual-homed;
- generated Docker commands create an internal network with `--internal`;
- open HTTP(S) mode allows public HTTP(S) through the proxy while denying private/local CIDRs;
- allowlist mode permits only configured public destinations through the proxy;
- non-HTTP access requires explicit service sidecars;
- integration tests demonstrate direct proxy bypass fails from the main container;
- integration tests demonstrate proxied public HTTP(S) succeeds;
- README/examples accurately describe the enforced network model and limitations.
