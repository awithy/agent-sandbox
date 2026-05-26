# agent-sandbox MVP Implementation Plan

Source design: `docs/mvp-design.md`  
Supporting requirements: `docs/mvp-specs.md`, `README.md`

## Global implementation rules

- Use Python for the MVP host CLI unless a later decision explicitly changes the stack.
- Follow red-green TDD for non-trivial behavior before implementation.
- Keep Docker integration tests opt-in; unit tests must not require Docker.
- Never grant broad host access as a shortcut: no privileged containers, no host network/PID namespace, no Docker socket mount, no implicit host home mount.
- Persist effective configuration before starting runtime resources.
- Avoid logging secrets or raw environment values; document that logs/sessions may still contain sensitive data.

---

## Task 1: Project scaffold, packaging, and CLI skeleton - DONE

### Goals
- Establish the Python package structure and executable CLI entrypoint.
- Add basic command dispatch for all MVP commands, even if some initially return `not implemented`.
- Create the test harness and developer workflow.

### Requirements
- Provide modules proposed in `docs/mvp-design.md#21-suggested-stack`.
- CLI commands must include: `init`, `create`, `start`, `attach`, `stop`, `rm`, `list`, `status`, `run`, `logs`, `sessions`, `auth export`, and `prune`.
- Use pytest for unit tests.

### Steps
1. Create `pyproject.toml` with package metadata, dependencies, console script, and test config.
2. Create package modules:
   - `agent_sandbox/__init__.py`
   - `agent_sandbox/cli.py`
   - `agent_sandbox/config.py`
   - `agent_sandbox/state.py`
   - `agent_sandbox/docker.py`
   - `agent_sandbox/credentials.py`
   - `agent_sandbox/network.py`
   - `agent_sandbox/lifecycle.py`
   - `agent_sandbox/audit.py`
   - `agent_sandbox/images.py`
   - `agent_sandbox/sessions.py`
3. Add `tests/` with a minimal CLI smoke test.
4. Implement argument parsing and command dispatch in `agent_sandbox/cli.py`.
5. Add `containers/`, `profiles/`, and placeholder static files only where needed by later tasks.

### Doc/code refs
- Design: `docs/mvp-design.md` sections 2.1, 8, 11.
- Specs: `docs/mvp-specs.md` sections 10, 12.
- New code: `agent_sandbox/cli.py`, `pyproject.toml`, `tests/`.

### Constraints
- Keep command handlers thin; delegate implementation to modules.
- Do not implement Docker behavior in the CLI parser.
- Avoid hard-coding user-specific paths outside state/config path helpers.

### Acceptance criteria
- `agent-sandbox --help` lists MVP commands.
- `pytest` runs successfully.
- CLI parser tests verify command dispatch for representative commands.
- The repository has the planned package/module layout.

---

## Task 2: State path model and initialization - DONE

### Goals
- Implement deterministic host state, log, and config directory resolution.
- Implement `agent-sandbox init`.
- Create metadata primitives used by later lifecycle commands.

### Requirements
- Default data directory: `~/.local/share/agent-sandbox`.
- Default log/state directory: `~/.local/state/agent-sandbox`.
- Default config directory: `~/.config/agent-sandbox`.
- Named sandbox paths and ephemeral run paths must match the design layout.
- Ephemeral run IDs must include timestamp plus short random suffix.

### Steps
1. Write failing tests for path resolution, sandbox path layout, run ID uniqueness, and metadata serialization.
2. Implement `StatePaths`/equivalent in `agent_sandbox/state.py`.
3. Implement directory creation for `init`, named sandboxes, and runs.
4. Implement `metadata.json` writing with creation time, kind, name/run-id, and retention days.
5. Wire `init` command to create base config/data/log directories.

### Doc/code refs
- Design: `docs/mvp-design.md` sections 3.2, 8.2, 9, 10.
- Specs: `docs/mvp-specs.md` sections 3, 10.3, 11.3.
- Code: `agent_sandbox/state.py`, `agent_sandbox/cli.py`, `tests/test_state.py`.

### Constraints
- Use filesystem-safe names for sandboxes and run IDs.
- Do not overwrite existing metadata unless the lifecycle action explicitly permits it.
- Use injectable clock/random providers in tests to avoid flaky assertions.

### Acceptance criteria
- `agent-sandbox init` creates config/data/log roots.
- Named sandbox and run path helpers produce the documented layout.
- Concurrent run ID tests demonstrate uniqueness.
- Metadata contains enough information for future prune without reloading old configs.

---

## Task 3: Configuration loading, merge, validation, and effective config output - DONE

### Goals
- Implement deterministic configuration resolution from defaults, host config, project config, selected profiles, sandbox/run config, and CLI overrides.
- Persist `effective-config.yaml` for every sandbox/run.

### Requirements
- Config sources in order:
  1. built-in defaults,
  2. `~/.config/agent-sandbox/config.yaml`,
  3. project `agent-sandbox.yaml`,
  4. CLI flags.
- Merge rules:
  - scalars replace,
  - maps recursively merge,
  - primitive lists append and de-duplicate preserving first occurrence,
  - named object lists merge by `name` when available,
  - sandbox/run entries override profile entries with the same `name`.
- Validate required fields, especially mounts and service rules.

### Steps
1. Write failing tests for source precedence, profile order, scalar/map/list merge behavior, named object merge behavior, and error messages.
2. Implement YAML loading and missing-file handling in `agent_sandbox/config.py`.
3. Implement merge functions with deterministic ordering.
4. Implement config models or structured validation for retention, profiles, sandboxes, mounts, env, credentials, sessions, allowlists, and services.
5. Implement resolver functions for named sandboxes and ephemeral runs.
6. Implement `write_effective_config(path, config)`.
7. Wire `create` and `run` preparation paths to persist `effective-config.yaml` before runtime resources start.

### Doc/code refs
- Design: `docs/mvp-design.md` sections 4.1, 4.2, 4.3, 9, 10.
- Specs: `docs/mvp-specs.md` sections 8, 13.
- Code: `agent_sandbox/config.py`, `agent_sandbox/lifecycle.py`, `tests/test_config.py`.

### Constraints
- Resolution must be stable across Python versions and repeated runs.
- Do not mutate source config dictionaries during merge.
- Validation errors must be actionable and include the config path/key where practical.

### Acceptance criteria
- Tests cover precedence and all documented merge rules.
- Effective configs are written as YAML under the sandbox/run state directory.
- Invalid config fails before credentials, Docker networks, or containers are created.
- Allowlist de-duplication preserves first occurrence.

---

## Task 4: Mount resolution and filesystem safety validation - DONE

### Goals
- Convert configured mounts into safe, absolute, Docker-ready bind specifications.
- Reject dangerous or incomplete mount declarations.

### Requirements
- Every mount must include `source`, `target`, and `mode`.
- Relative mount sources resolve against the project config directory.
- Modes must be read-only or read-write (`ro`/`rw`).
- Reject implicit or dangerous mounts such as the host home directory unless explicitly allowed by config.
- Reject Docker socket mounts.

### Steps
1. Write failing tests for relative path resolution, required fields, mode validation, home directory rejection, Docker socket rejection, and read-only flag rendering.
2. Implement mount validation helpers in `agent_sandbox/config.py` or a dedicated module if needed.
3. Implement conversion to Docker mount objects consumed by `agent_sandbox/docker.py`.
4. Add validation integration in config resolution.

### Doc/code refs
- Design: `docs/mvp-design.md` sections 5.2, 6.1.
- Specs: `docs/mvp-specs.md` sections 4.2, 4.4, 13.
- Code: `agent_sandbox/config.py`, `agent_sandbox/docker.py`, `tests/test_mounts.py`.

### Constraints
- Do not silently create missing host source paths unless a later explicit config option allows it.
- Avoid path-prefix bugs; use `Path.resolve()` and exact comparisons where possible.
- Keep home-directory exceptions explicit and auditable.

### Acceptance criteria
- Invalid or dangerous mounts fail with clear diagnostics.
- Valid mounts produce Docker `--mount type=bind,...` arguments.
- Read-only mounts include the Docker read-only marker.
- Tests prove project-relative sources resolve relative to `agent-sandbox.yaml`, not the current working directory.

---

## Task 5: Base image assets and Docker command planner - DONE

### Goals
- Add base container assets and a Docker planner that generates hardened Docker commands.
- Keep command generation unit-testable without Docker.

### Requirements
- Base image includes Node.js, pi CLI, tmux, certificates, shell utilities, and a non-root `agent` user.
- The active user must not get passwordless sudo by default.
- Generated Docker run/create commands must include hardening flags:
  - non-root `--user` where practical,
  - `--cap-drop=ALL`,
  - `--security-opt=no-new-privileges`,
  - no `--privileged`,
  - no host network/PID/user namespace sharing,
  - no Docker socket mount,
  - explicit mounts only,
  - per-sandbox/run Docker network.

### Steps
1. Write failing tests for Docker command generation and forbidden flag exclusion.
2. Implement `DockerClient`/planner abstraction in `agent_sandbox/docker.py` with injectable executor.
3. Implement network/container/proxy/service resource naming helpers.
4. Add `containers/Dockerfile.base` and `containers/entrypoint.sh`.
5. Add image selection/build planning in `agent_sandbox/images.py`.
6. Add optional `agent-sandbox build` if needed by packaging/development, while keeping the minimum command set intact.

### Doc/code refs
- Design: `docs/mvp-design.md` sections 5.1, 5.2, 7.3, 8.
- Specs: `docs/mvp-specs.md` sections 4.2, 5.1, 9, 13.
- Code: `agent_sandbox/docker.py`, `agent_sandbox/images.py`, `containers/Dockerfile.base`, `containers/entrypoint.sh`, `tests/test_docker.py`.

### Constraints
- Do not require Docker for unit tests.
- Do not mount `/var/run/docker.sock` under any config path.
- Rootless Docker unsupported features must produce clear diagnostics or require explicit opt-in degradation.

### Acceptance criteria
- Docker planner tests prove required hardening flags are present and forbidden flags are absent.
- Generated commands use per-sandbox/per-run network names.
- Base Dockerfile creates and uses a non-root `agent` user.
- Entrypoint can start tmux for interactive mode or execute a command for ephemeral mode.

---

## Task 6: Credential copying and pi session persistence - DONE

### Goals
- Copy configured pi credential/config files into sandbox/run state.
- Mount copied credentials and persistent pi session directories into the container.
- Implement session listing/lookup primitives.

### Requirements
- Credentials are copied at create/run preparation time.
- The sandbox sees the copied credential directory as pi config/home location.
- Host credential sources are not live-mounted and are not mutated by default.
- `auth export NAME` is the only MVP write-back path if write-back is implemented.
- Audit events record copy/export actions without secret contents.

### Steps
1. Write failing tests for credential source path selection, copy behavior, missing source handling, host-source immutability, and export behavior if included.
2. Implement credential source discovery/configuration in `agent_sandbox/credentials.py`.
3. Implement safe recursive copy preserving file modes where practical.
4. Add Docker mounts/env for copied credentials and `pi-sessions`.
5. Implement `agent_sandbox/sessions.py` for `sessions NAME_OR_RUN`.
6. Wire audit events for copy/export.

### Doc/code refs
- Design: `docs/mvp-design.md` sections 3.2, 6.2, 8, 9, 12.
- Specs: `docs/mvp-specs.md` sections 4.3, 5.2, 5.3, 5.4, 11.
- Code: `agent_sandbox/credentials.py`, `agent_sandbox/sessions.py`, `agent_sandbox/docker.py`, `agent_sandbox/audit.py`, `tests/test_credentials.py`, `tests/test_sessions.py`.

### Constraints
- Never log credential file contents.
- Default behavior must protect host credentials from sandbox mutation.
- Source paths must be configurable because exact pi credential locations are an open decision.

### Acceptance criteria
- Tests prove sandbox credential mutations cannot affect host source files.
- Credentials and pi sessions have documented state paths.
- `agent-sandbox sessions NAME_OR_RUN` locates retained session artifacts.
- `auth export` is explicit, audited, and absent/disabled if not safely implemented.

---

## Task 7: Audit logging and lifecycle event artifacts - DONE

### Goals
- Provide append-only lifecycle event logs and artifact collection helpers.
- Make lifecycle behavior auditable without exposing secrets intentionally.

### Requirements
- Event entries include timestamp, sandbox/run id, action, status, and high-level details.
- Persist container logs, tmux logs where practical, proxy logs, service logs, command logs, and exit status.
- `logs NAME_OR_RUN` must locate and display or list relevant artifacts.

### Steps
1. Write failing tests for event format, append behavior, secret redaction policy, and artifact path lookup.
2. Implement `agent_sandbox/audit.py` with JSON-lines or similarly parseable append-only logs.
3. Add event calls in create/start/attach/stop/rm/run/prune/auth paths.
4. Implement `logs` command to print paths or stream selected artifacts.
5. Add documentation note in README or command help that retained logs/sessions may contain secrets.

### Doc/code refs
- Design: `docs/mvp-design.md` sections 9, 8.1, 8.2.
- Specs: `docs/mvp-specs.md` section 11.
- Code: `agent_sandbox/audit.py`, `agent_sandbox/lifecycle.py`, `agent_sandbox/cli.py`, `tests/test_audit.py`.

### Constraints
- Avoid recording full environment variable values.
- Avoid recording credential paths with secret-bearing filenames if possible; high-level action is enough.
- Event writes should be append-only and robust to repeated actions.

### Acceptance criteria
- Lifecycle commands emit parseable events.
- `logs NAME_OR_RUN` can find required artifact locations.
- Tests verify sensitive values are not intentionally written by audit helpers.
- Event logs remain after stop/rm unless explicit state deletion is requested.

---

## Task 8: Network controls: Tinyproxy and explicit TCP service rules - DONE

### Goals
- Implement per-sandbox/per-run HTTP(S) proxy configuration and explicit non-HTTP service planning.
- Ensure main containers receive only controlled network access.

### Requirements
- Effective HTTP/HTTPS allowlist is merged from defaults, profiles, sandbox/run config, and CLI flags.
- Render Tinyproxy config from the effective allowlist.
- Start proxy resource associated with the sandbox/run.
- Main container receives `HTTP_PROXY`, `HTTPS_PROXY`, and `NO_PROXY` env vars.
- Non-HTTP services are named, explicit, enabled/disabled, and narrowly forwarded.
- Each sandbox/run has its own Docker network.

### Steps
1. Write failing tests for allowlist rendering, proxy env generation, non-HTTP service validation, service plan generation, and no cross-sandbox network reuse.
2. Add `containers/tinyproxy.conf.tmpl`.
3. Implement proxy config renderer and resource planner in `agent_sandbox/network.py`.
4. Implement Docker network creation/removal planning in `agent_sandbox/docker.py`.
5. Implement non-HTTP service plan generation. Choose the MVP forwarding mechanism after documenting the decision in code comments or docs.
6. Wire proxy/services start-stop into lifecycle orchestration.
7. Record effective allowlist and rendered proxy path in audit artifacts.

### Doc/code refs
- Design: `docs/mvp-design.md` sections 7.1, 7.2, 7.3, 8.
- Specs: `docs/mvp-specs.md` sections 7, 8.4, 13.
- Code: `agent_sandbox/network.py`, `agent_sandbox/docker.py`, `containers/tinyproxy.conf.tmpl`, `tests/test_network.py`.

### Constraints
- Do not use host networking as a shortcut.
- Do not grant broad internet or LAN access for one service rule.
- Sidecar/process lifecycle must be tied to the owning sandbox/run.

### Acceptance criteria
- Proxy config contains only the effective allowlist entries.
- Main container env points to the per-sandbox/per-run proxy endpoint.
- Service plans expose only enabled named services.
- Tests prove separate sandboxes/runs use separate network/resource names.

---

## Task 9: Interactive sandbox lifecycle - DONE

### Goals
- Implement named sandbox create/start/attach/stop/rm/list/status behavior.
- Preserve state, credentials, and pi sessions across restarts.

### Requirements
- `create NAME` resolves config, creates state/log dirs, copies credentials, persists effective config, and creates network/proxy metadata.
- `start NAME` starts proxy/services, starts the main container if needed, starts or attaches tmux, and writes events.
- `attach NAME` executes Docker attach/exec to tmux.
- `stop NAME` stops main container and sidecars while preserving state.
- `rm NAME` removes runtime resources and optionally retained state only when explicitly requested.
- `list` and `status NAME` report sandbox state.

### Steps
1. Write failing orchestration tests using fake Docker/network/credential/audit components.
2. Implement lifecycle service functions in `agent_sandbox/lifecycle.py`.
3. Wire CLI handlers to lifecycle functions.
4. Implement container naming and status inspection via Docker wrapper.
5. Implement tmux start/attach command generation.
6. Add artifact collection on stop/rm where practical.

### Doc/code refs
- Design: `docs/mvp-design.md` sections 8.1, 9, 10.
- Specs: `docs/mvp-specs.md` sections 3.2, 6, 10.1, 10.3.
- Code: `agent_sandbox/lifecycle.py`, `agent_sandbox/cli.py`, `agent_sandbox/docker.py`, `agent_sandbox/audit.py`, `tests/test_lifecycle_interactive.py`.

### Constraints
- Lifecycle should be idempotent where practical: repeated `start`/`stop` should produce clear, safe behavior.
- Do not delete persisted sessions or credentials on stop.
- Do not start runtime resources if config validation or credential copy fails.

### Acceptance criteria
- Mocked orchestration tests verify calls occur in the required order.
- `create` persists metadata and effective config before runtime start.
- `start` results in a running main container and proxy/service resources in planner/fake tests.
- `attach` uses `docker exec -it <container> tmux attach ...` or equivalent.
- `stop` preserves state directories.

---

## Task 10: Ephemeral run lifecycle and exit-code propagation - DONE

### Goals
- Implement isolated one-off sandbox runs suitable for unattended automation.
- Return the child command exit code exactly.

### Requirements
- `run [NAME|--profile PROFILE] -- COMMAND...` allocates a run ID, resolves config, creates state/log dirs, copies credentials, starts proxy/services, runs the command, streams/captures output, cleans runtime resources, records exit status, and returns the command exit status.
- Run artifacts are retained according to policy.

### Steps
1. Write failing tests for run ID allocation, orchestration order, command construction, output capture hooks, cleanup on failure, and exit-code propagation.
2. Implement ephemeral resolver in `agent_sandbox/config.py` if separate from named sandbox resolver.
3. Implement `run_ephemeral` in `agent_sandbox/lifecycle.py`.
4. Add command log and exit status artifact writing in `agent_sandbox/audit.py`.
5. Ensure cleanup runs in `finally` paths for normal failures and command non-zero exits.
6. Wire CLI `run` parser for `--` command separation and profile overrides.

### Doc/code refs
- Design: `docs/mvp-design.md` sections 3.2, 8.2, 9, 10.
- Specs: `docs/mvp-specs.md` sections 3.3, 10.2, 11.
- Code: `agent_sandbox/lifecycle.py`, `agent_sandbox/cli.py`, `agent_sandbox/config.py`, `agent_sandbox/audit.py`, `tests/test_lifecycle_ephemeral.py`.

### Constraints
- Always attempt proxy/service/container cleanup after command completion or failure.
- Preserve logs and metadata even when the command fails.
- Do not swallow non-zero child exit codes.

### Acceptance criteria
- Tests prove the CLI returns the child command exit code.
- Runtime resources are stopped/removed after ephemeral runs.
- `metadata.json`, `effective-config.yaml`, `events.log`, `command.log`, and exit status artifacts are retained.
- Multiple concurrent run IDs do not collide.

---

## Task 11: Retention and prune - DONE

### Goals
- Implement retention policy and artifact pruning for old sandbox/run state/logs.

### Requirements
- Default retention is 30 days.
- Metadata includes creation time and retention days.
- `agent-sandbox prune` removes only artifacts older than their effective retention policy.
- Prune must operate without reconstructing old config.

### Steps
1. Write failing tests for eligibility calculation, default retention, per-artifact retention, corrupt/missing metadata handling, and safe deletion boundaries.
2. Implement prune candidate scanning in `agent_sandbox/state.py`.
3. Implement deletion and audit events in `agent_sandbox/lifecycle.py` or a dedicated retention helper.
4. Wire `prune` CLI with dry-run option if practical.

### Doc/code refs
- Design: `docs/mvp-design.md` sections 3.2, 9, 10.
- Specs: `docs/mvp-specs.md` sections 11.3, 13.
- Code: `agent_sandbox/state.py`, `agent_sandbox/lifecycle.py`, `agent_sandbox/audit.py`, `tests/test_prune.py`.

### Constraints
- Never delete outside configured agent-sandbox data/log roots.
- Be conservative when metadata is missing or malformed; skip or require explicit force.
- Do not remove active/running sandbox resources.

### Acceptance criteria
- Prune tests remove eligible artifacts and preserve ineligible/current artifacts.
- Default 30-day retention applies when no override exists.
- Prune emits audit events for removed/skipped artifacts.
- Deletion boundaries are tested to prevent path traversal mistakes.

---

## Task 12: Built-in provider and development profiles - DONE

### Goals
- Provide reusable default profiles for common model providers and development package/source access.

### Requirements
- Include profiles for OpenAI, Anthropic, npm, and GitHub.
- Profiles must be optional and selected explicitly unless used by a configured default.
- Profiles should be easy to update as endpoints change.

### Steps
1. Create `profiles/openai.yaml`, `profiles/anthropic.yaml`, `profiles/npm.yaml`, and `profiles/github.yaml`.
2. Add config loader support for built-in profile files.
3. Write tests that built-in profiles merge in deterministic order when selected.
4. Document how to select profiles in project config.

### Doc/code refs
- Design: `docs/mvp-design.md` sections 2.1, 7.1, 11.
- Specs: `docs/mvp-specs.md` sections 7.3, 7.4, 8.3.
- Code: `profiles/*.yaml`, `agent_sandbox/config.py`, `tests/test_profiles.py`, `README.md`.

### Constraints
- Do not assert endpoint lists are complete forever; make them maintainable.
- Do not implicitly grant package/source access to every sandbox.

### Acceptance criteria
- Built-in profiles can be selected by name.
- Effective configs show selected profile contributions.
- Tests verify allowlist de-duplication across profile combinations.
- README includes a minimal config example using profiles.

---

## Task 13: Opt-in Docker integration tests and end-to-end smoke path - DONE

### Goals
- Validate core behavior against real rootless Docker without making normal unit tests depend on Docker.

### Requirements
- Integration tests must be behind an opt-in marker/environment variable.
- Cover at least one interactive create/start/stop path and one ephemeral run path when Docker is available.

### Steps
1. Add pytest marker, e.g. `integration`, and skip unless `AGENT_SANDBOX_RUN_DOCKER_TESTS=1`.
2. Add fixture checks for Docker availability and rootless mode where practical.
3. Add a minimal ephemeral run test using a harmless command.
4. Add a minimal named sandbox start/stop test.
5. Ensure tests clean up containers, networks, and state directories.

### Doc/code refs
- Design: `docs/mvp-design.md` sections 2.2, 5, 8, 10.
- Specs: `docs/mvp-specs.md` sections 2, 4, 10.
- Code: `tests/integration/`, `agent_sandbox/docker.py`, `agent_sandbox/lifecycle.py`.

### Constraints
- Integration tests must never run by default.
- Tests must use temporary state/config roots.
- Cleanup must run even on failure.

### Acceptance criteria
- Default `pytest` does not require Docker.
- Opt-in integration test command exercises real Docker successfully in a suitable environment.
- Integration tests verify hardened flags indirectly where inspectable.

---

## Task 14: Documentation, examples, and release readiness - DONE

### Goals
- Provide enough user and developer documentation to install, configure, run, and troubleshoot the MVP.

### Requirements
- Document security posture, limitations, logs/secrets warning, config sources, lifecycle commands, profiles, mounts, credentials, network controls, and retention.
- Include minimal examples for interactive and ephemeral usage.

### Steps
1. Update `README.md` from planning-stage wording to MVP usage wording.
2. Add an example `agent-sandbox.yaml` showing profiles, mounts, credentials, sessions, and service rules.
3. Document rootless Docker assumptions and common diagnostics.
4. Document how to run unit and opt-in integration tests.
5. Add changelog/release notes if packaging requires it.

### Doc/code refs
- Existing docs: `README.md`, `docs/mvp-design.md`, `docs/mvp-specs.md`.
- New docs/examples: `examples/agent-sandbox.yaml` or README sections.
- Code refs: all CLI commands in `agent_sandbox/cli.py`.

### Constraints
- Do not overstate the security boundary; keep the Docker threat-model caveat visible.
- Keep examples safe: no host home mount, no Docker socket mount, no unrestricted network profile.

### Acceptance criteria
- A new user can follow README instructions to initialize, create, start, attach, stop, run ephemeral tasks, view logs/sessions, and prune.
- Documentation clearly warns that logs and sessions may contain secrets.
- Examples pass config validation tests or are covered by a docs/example parsing test if they encode product behavior.

---

## Suggested delivery order

1. Task 1: Project scaffold, packaging, and CLI skeleton
2. Task 2: State path model and initialization
3. Task 3: Configuration loading, merge, validation, and effective config output
4. Task 4: Mount resolution and filesystem safety validation
5. Task 5: Base image assets and Docker command planner
6. Task 6: Credential copying and pi session persistence
7. Task 7: Audit logging and lifecycle event artifacts
8. Task 8: Network controls: Tinyproxy and explicit TCP service rules
9. Task 9: Interactive sandbox lifecycle
10. Task 10: Ephemeral run lifecycle and exit-code propagation
11. Task 11: Retention and prune
12. Task 12: Built-in provider and development profiles
13. Task 13: Opt-in Docker integration tests and end-to-end smoke path
14. Task 14: Documentation, examples, and release readiness

## Open decisions to resolve before/during implementation

- Exact pi credential source paths and whether they vary by pi version.
- Whether Tinyproxy runs as a sidecar container or host process.
- First implementation mechanism for non-HTTP TCP forwarding.
- Whether environment customization is implemented with generated Dockerfiles, selected prebuilt images, or both.
- Exact packaging/distribution format for the host CLI.
