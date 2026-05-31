# Public HTTP(S) workspace sample

This sample demonstrates the AS-1 default manual-test workflow:

- one writable project workspace mounted at `/workspace`;
- public HTTP(S) access only through the managed proxy (`network.http.mode: open`);
- private, loopback, link-local, and local/LAN HTTP(S) destinations denied by the proxy;
- no host home mount, no Docker socket mount, no privileged runtime, and no supported arbitrary raw TCP/UDP internet egress from the main container.

## Manual smoke test

From this directory:

```bash
agent-sandbox create web
agent-sandbox start web
agent-sandbox attach web
```

Inside the attached sandbox, expected outcomes:

```bash
# Proxied public HTTP(S) should succeed.
curl -I https://example.com

# Direct proxy bypass should fail because the main container is internal-only.
curl --noproxy '*' -I https://example.com

# Private/LAN destinations should be denied by the proxy by default.
curl -I http://192.168.1.1
```

Stop and clean up runtime resources when finished:

```bash
agent-sandbox stop web
agent-sandbox rm web
```

Ephemeral run smoke path:

```bash
agent-sandbox run web-check -- sh -lc 'pwd; curl -I https://example.com'
```

Do not unset proxy environment variables as a normal workflow; the direct-bypass command above is only a test that bypass attempts fail.
