# Lifecycle commands

## Initialize

```bash
agent-sandbox init
```

Creates the default config, data, and log/state roots.

## Named interactive sandboxes

```bash
agent-sandbox create dev
agent-sandbox start dev
agent-sandbox attach dev
agent-sandbox status dev
agent-sandbox stop dev
agent-sandbox rm dev
```

`create` resolves config, creates retained state directories, writes metadata and `effective-config.yaml`, copies credentials, renders network artifacts, and emits audit events.

`start` creates the internal network, creates an egress network when sidecars need it, starts proxy/service sidecars, then creates/starts the main tmux container on the internal network only.

`attach` uses Docker exec to attach to the sandbox tmux session.

`stop` stops the main container and removes sidecars/networks while preserving retained state, copied credentials, sessions, logs, and metadata.

`rm` removes runtime resources. Add `--delete-state` only when you also want retained data/logs removed:

```bash
agent-sandbox rm dev --delete-state
```

List named sandboxes:

```bash
agent-sandbox list
```

## Ephemeral runs

```bash
agent-sandbox run review -- pi -p "Review this workspace"
agent-sandbox run --profile github -- python -c 'print("hello")'
```

`run` allocates a timestamped run ID, resolves config, prepares state, starts sidecars, runs the child command in a one-off main container, records command output and exit status, and removes runtime resources in cleanup paths. The CLI returns the child command exit code.

## Logs and sessions

```bash
agent-sandbox logs dev
agent-sandbox sessions dev
agent-sandbox logs 20260531T120000Z-a1b2c3
agent-sandbox sessions 20260531T120000Z-a1b2c3
```

These commands locate retained artifacts by sandbox name or run ID. Treat returned paths as sensitive.

## Credentials

```bash
agent-sandbox auth export dev
```

Exports credential changes only when the effective config has a safe `credentials.export_destination`.

## Retention and prune

```bash
agent-sandbox prune --dry-run
agent-sandbox prune
```

Prune uses each instance's `metadata.json`; it does not reconstruct old config. Missing or malformed metadata is skipped conservatively, and running named sandboxes are not pruned.
