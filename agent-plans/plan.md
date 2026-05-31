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

---

# AS-1 Post-MVP Implementation Plan: Enforced Proxy-Only Network Egress

Source design: `workflows/changes/AS-1/design.md`  
Current MVP refs: `docs/mvp-design.md`, `docs/mvp-specs.md`, `README.md`

## AS-1 implementation rules

- Preserve the existing MVP behavior unless a task explicitly changes it.
- Follow red-green TDD for network policy, Docker command planning, lifecycle orchestration, and docs/example validation.
- Unit tests must not require Docker; real Docker checks remain opt-in integration tests.
- Fail closed when enforced network isolation cannot be planned or created.
- Never implement broad access by using privileged containers, host networking, host PID/user namespace sharing, Docker socket mounts, or host firewall mutation.
- Treat “open internet” as public HTTP/HTTPS through a proxy, not arbitrary raw TCP/UDP access from the main container.
- Keep documentation honest about Docker’s threat-model limits while accurately documenting the stronger AS-1 network posture.

---

## Task 15: AS-1 network policy config model and validation - DONE

### Goals
- Introduce an explicit network policy model for enforced HTTP(S) egress.
- Preserve compatibility with existing `http_allowlist` configuration.
- Make “open public HTTP(S)” explicit and auditable.

### Requirements
- Add `network.http.mode` with supported values: `allowlist`, `open`, and `none`.
- Add `network.http.deny_private`, defaulting to `true`.
- Add optional proxy image/config keys needed by later tasks, without starting runtime resources here.
- Existing `http_allowlist` must continue to work and imply `allowlist` mode when `network.http.mode` is omitted.
- Invalid modes, non-boolean `deny_private`, and contradictory config must fail during config validation.

### Steps
1. Write failing config tests for default mode resolution, legacy `http_allowlist` compatibility, explicit `open`, explicit `none`, invalid values, and merge precedence.
2. Add structured helpers in `agent_sandbox/config.py` to normalize HTTP policy into the effective config.
3. Ensure `write_effective_config()` persists the normalized policy.
4. Add tests proving selected profiles can contribute `network.http` fragments deterministically.
5. Update sample configs only after validation behavior is green.

### Doc/code refs
- Design: `workflows/changes/AS-1/design.md` sections “HTTP(S) policy model” and “Full outbound internet clarification”.
- Current config code: `agent_sandbox/config.py`, `tests/test_config.py`, `tests/test_profiles.py`.
- Current examples: `examples/agent-sandbox.yaml`, `tests/test_examples.py`.

### Constraints
- Do not break existing MVP configs that only use `http_allowlist`.
- Do not silently convert `open` into unrestricted non-proxy networking.
- Keep validation errors actionable and path-specific.

### Acceptance criteria
- Unit tests cover all supported HTTP modes and invalid inputs.
- Effective config contains a normalized `network.http` section.
- Legacy allowlist-only configs still validate and retain deny-by-default semantics.
- `network.http.mode: open` is explicit in the effective config and does not imply non-HTTP access.

---

## Task 16: Docker network primitives for internal and egress networks - DONE

### Goals
- Add Docker command planning support for per-instance internal and egress networks.
- Keep network command generation testable without Docker.

### Requirements
- Add role-aware network names:
  - `agent-sandbox-<kind>-<id>-internal`,
  - `agent-sandbox-<kind>-<id>-egress`.
- Add Docker `network create --internal` support.
- Add Docker `network connect` support with optional aliases.
- Preserve legacy single-network name helpers for cleanup/migration where needed.

### Steps
1. Write failing tests in `tests/test_docker.py` for internal/egress name generation, `network create --internal`, normal egress network creation, and `network connect` args.
2. Implement network role helpers in `agent_sandbox/docker.py`.
3. Extend `DockerClient` with `network_connect()` and any small command rendering helpers.
4. Add validation tests for resource names and aliases.
5. Refactor existing callers only where required to keep current tests green.

### Doc/code refs
- Design: `workflows/changes/AS-1/design.md` sections “Docker planning changes” and “Why Docker --internal is the key change”.
- Code: `agent_sandbox/docker.py`, `tests/test_docker.py`.
- Current network planner: `agent_sandbox/network.py`.

### Constraints
- Do not require Docker in unit tests.
- Do not remove old `network_name()` until lifecycle cleanup can handle legacy resources.
- Do not attach the main container to egress-capable networks in any new planner API.

### Acceptance criteria
- Docker planning tests prove internal networks include `--internal`.
- Egress network plans do not include `--internal`.
- Network connect args support aliases for proxy/service sidecars.
- Legacy network name helper remains available for cleanup compatibility.

---

## Task 17: Proxy engine and policy rendering for public HTTP(S) with private CIDR denial - DONE

### Goals
- Replace or augment Tinyproxy with a proxy policy renderer that can deny private/local CIDRs.
- Support both allowlist mode and open-public-HTTP(S) mode.

### Requirements
- Render proxy config for:
  - `network.http.mode: allowlist`, allowing only configured domains;
  - `network.http.mode: open`, allowing public HTTP(S) while denying private/local/link-local destinations;
  - `network.http.mode: none`, planning no HTTP proxy.
- Include IPv4 and IPv6 private/local deny ACLs when `deny_private: true`.
- Select or add proxy container assets suitable for non-root/rootless Docker operation.
- Keep generated policy artifacts auditable.

### Steps
1. Write failing tests in `tests/test_network.py` for allowlist rendering, open-mode rendering, private CIDR deny rules, IPv6 deny rules, and proxy-disabled mode.
2. Choose the AS-1 proxy implementation path:
   - preferred: add Squid config template/assets, or
   - compatibility path: retain Tinyproxy only for allowlist mode and require Squid for `open` + `deny_private`.
3. Implement proxy policy models/renderers in `agent_sandbox/network.py` or a focused module if it becomes large.
4. Add/update container assets under `containers/` as needed.
5. Persist rendered proxy config and policy summary under the instance network artifact directory.
6. Keep old Tinyproxy tests passing or deliberately update them with compatibility assertions.

### Doc/code refs
- Design: `workflows/changes/AS-1/design.md` sections “HTTP(S) proxy implementation” and “Security considerations”.
- Current code/assets: `agent_sandbox/network.py`, `containers/tinyproxy.conf.tmpl`, `tests/test_network.py`.
- Image selection/build code: `agent_sandbox/images.py`, `containers/Dockerfile.base` if new assets are packaged.

### Constraints
- Do not claim private CIDR denial unless the rendered proxy policy enforces it after destination resolution.
- Do not implement `open` mode by clearing the proxy filter while leaving main direct egress available.
- Do not grant proxy sidecars extra Linux capabilities unless a later task justifies it explicitly.

### Acceptance criteria
- Tests prove allowlist mode allows only configured domains.
- Tests prove open mode includes public allow behavior plus private/local deny rules.
- Tests prove proxy-disabled mode does not generate proxy env or proxy sidecar plans.
- Rendered artifacts are deterministic and included in audit/network artifact output.

---

## Task 18: Dual-network resource planner for proxy and service sidecars - DONE

### Goals
- Plan the AS-1 topology: main container on internal network only; egress-capable sidecars dual-homed.
- Preserve explicit non-HTTP service behavior while preventing broad main-container egress.

### Requirements
- `NetworkResources` must represent internal and egress networks separately.
- Proxy sidecar primary network must be internal with stable alias such as `proxy`.
- Proxy sidecar must have an egress network attachment when HTTP mode is not `none`.
- Service sidecars must be created on internal network with configured aliases and connected to egress.
- Main container plans must use the internal network only.
- Network artifact JSON must record topology and policy.

### Steps
1. Write failing unit tests for network resource planning with HTTP allowlist, HTTP open, HTTP none, enabled services, disabled services, and multiple concurrent sandbox/run IDs.
2. Refactor `agent_sandbox/network.py` data classes to include `internal_network_name`, optional `egress_network_name`, proxy plan, service plans, and sidecar egress attachments.
3. Update `proxy_environment()` to use the stable internal proxy alias rather than a container name that implies topology.
4. Update `_container_plan()` in `agent_sandbox/lifecycle.py` to use the internal network for main containers.
5. Update artifact writing to include topology JSON, policy JSON, and rendered proxy config paths.
6. Ensure tests prove no cross-sandbox network reuse.

### Doc/code refs
- Design: `workflows/changes/AS-1/design.md` sections “Proposed architecture”, “Non-HTTP service rules”, and “Environment variables”.
- Code: `agent_sandbox/network.py`, `agent_sandbox/lifecycle.py`, `agent_sandbox/docker.py`.
- Tests: `tests/test_network.py`, `tests/test_lifecycle_interactive.py`, `tests/test_lifecycle_ephemeral.py`.

### Constraints
- Do not attach main container plans to egress networks.
- Do not put broad Docker network ranges into `NO_PROXY`.
- Explicit service rules may target private/LAN addresses only because each rule is a deliberate named exception.

### Acceptance criteria
- Unit tests prove the main container uses only the internal network.
- Unit tests prove proxy/service sidecars are dual-homed when they need egress.
- HTTP-disabled configs create no proxy sidecar and no proxy env.
- Network artifacts clearly show internal and egress network names and sidecar attachments.

---

## Task 19: Lifecycle orchestration for AS-1 topology and cleanup - DONE

### Goals
- Start and stop runtime resources in the correct AS-1 order.
- Make cleanup idempotent and migration-safe.

### Requirements
- Startup order:
  1. create internal network with `--internal`,
  2. create egress network when needed,
  3. create proxy on internal network with alias,
  4. connect proxy to egress,
  5. start proxy,
  6. create/connect/start service sidecars,
  7. create/start main container on internal network only.
- Stop/remove order must remove containers before networks.
- Ephemeral runs must clean all runtime resources in `finally` paths.
- Cleanup should best-effort remove legacy single-network resources.

### Steps
1. Write failing fake-Docker lifecycle tests for named start/stop/rm call order and ephemeral run cleanup order.
2. Implement `start_network_resources()` and `stop_network_resources()` for dual-network resources.
3. Update `start_named_sandbox()`, `stop_named_sandbox()`, `remove_named_sandbox()`, and `run_ephemeral()` to use the AS-1 planner.
4. Add failed-event audit coverage when network or sidecar startup fails.
5. Ensure repeated stop/rm remains safe when some resources are already absent.
6. Keep existing lifecycle tests green by updating fakes for new Docker calls.

### Doc/code refs
- Design: `workflows/changes/AS-1/design.md` sections “Lifecycle orchestration” and “Migration and compatibility”.
- Code: `agent_sandbox/lifecycle.py`, `agent_sandbox/network.py`, `agent_sandbox/docker.py`, `agent_sandbox/audit.py`.
- Tests: `tests/test_lifecycle_interactive.py`, `tests/test_lifecycle_ephemeral.py`, `tests/test_network.py`.

### Constraints
- Always clean up ephemeral runtime resources after command completion or failure.
- Do not delete persisted state/logs/sessions during stop.
- Fail closed if internal network creation fails.
- Avoid swallowing non-zero child command exit codes.

### Acceptance criteria
- Fake orchestration tests verify the required startup and teardown order.
- Tests prove ephemeral cleanup removes main, sidecars, egress network, and internal network.
- Tests prove legacy single-network cleanup is attempted without failing modern cleanup.
- Failed network startup emits a parseable audit event without exposing secrets.

---

## Task 20: Opt-in Docker integration tests for enforced egress - DONE

### Goals
- Validate AS-1 against a real Docker daemon without making unit tests depend on Docker.
- Prove direct proxy bypass fails while proxied public HTTP(S) works.

### Requirements
- Integration tests remain behind `AGENT_SANDBOX_RUN_DOCKER_TESTS=1` and `pytest -m integration`.
- Tests must use temporary state/config roots and clean up containers/networks even on failure.
- Tests should inspect Docker network attachments where possible.
- Tests should skip with clear diagnostics if Docker/rootless features required by AS-1 are unavailable.

### Steps
1. Write integration tests that create an AS-1 ephemeral run or named sandbox with `network.http.mode: open`.
2. Verify direct bypass fails from the main container, e.g. unset proxy env and attempt direct `curl --noproxy '*'` to a public HTTPS endpoint.
3. Verify proxied public HTTP(S) succeeds.
4. Verify proxy-denied private/local HTTP(S) behavior with a deterministic test target when practical.
5. Inspect Docker metadata to prove main is attached only to `*-internal` and proxy is attached to both internal and egress networks.
6. Add cleanup helpers for new network names and legacy names.

### Doc/code refs
- Design: `workflows/changes/AS-1/design.md` section “Integration tests, opt-in”.
- Current integration tests: `tests/integration/test_docker_smoke.py`.
- Code: `agent_sandbox/docker.py`, `agent_sandbox/network.py`, `agent_sandbox/lifecycle.py`.

### Constraints
- Default `pytest` must not require Docker.
- Avoid flaky external dependencies where possible; use short timeouts and clear skip/fail messages.
- Do not run tests that require privileged Docker or host network access.

### Acceptance criteria
- Default test suite still passes without Docker.
- Opt-in integration tests demonstrate direct main-container egress is blocked.
- Opt-in integration tests demonstrate proxied public HTTP(S) succeeds.
- Docker inspect assertions prove the intended network topology.

---

## Task 21: User-facing sample project for public HTTP(S), no LAN, workspace-only access - DONE

### Goals
- Provide a realistic sample project for manual testing of AS-1.
- Demonstrate the common workflow: one writable workspace, public HTTP(S) through proxy, no local/LAN access by default.

### Requirements
- Add or update an example config using `network.http.mode: open` and one workspace mount.
- Keep the sample safe: no host home mount, no Docker socket, no privileged runtime, no direct raw-network claims.
- Include a README or comments explaining what is and is not allowed.
- Cover sample parsing/validation with tests.

### Steps
1. Write/update example validation tests that load the sample config and assert normalized HTTP policy, workspace mount path, and selected profiles if any.
2. Add a sample under `examples/` or document the externally created sample path convention.
3. Include manual smoke commands for `agent-sandbox create/start/attach/stop` and `agent-sandbox run`.
4. Add expected outcomes for proxied and direct-bypass network checks after AS-1 is implemented.
5. Ensure docs do not claim arbitrary non-HTTP internet access.

### Doc/code refs
- Existing example: `examples/agent-sandbox.yaml`, `tests/test_examples.py`.
- User sample path: `~/projects/agent-sandbox-samples/internet-workspace` for manual local experiments.
- Design: `workflows/changes/AS-1/design.md` section “Sample config for first manual test”.

### Constraints
- Repository examples must be portable and not depend on user-specific absolute paths.
- Do not include real credentials or secret-looking values.
- Do not instruct users to disable proxy env as a supported workflow except for bypass-failure testing.

### Acceptance criteria
- Example config validates in automated tests.
- Example mounts only a project workspace directory.
- Example documents public HTTP(S) proxy mode and private/LAN denial clearly.
- Manual test commands are copy-pastable from docs.

---

## Task 22: Refactor MVP docs into longer-lived product documentation - DONE

### Goals
- Move beyond MVP planning docs toward maintainable product/developer docs.
- Update security and network documentation to reflect AS-1 accurately.

### Requirements
- Keep historical MVP docs available or clearly marked as historical planning material.
- Add longer-lived docs for:
  - architecture/design,
  - configuration reference,
  - network/security model,
  - lifecycle commands,
  - development/testing.
- README should become a concise getting-started guide that links to detailed docs.
- Docs must warn about Docker threat-model limits and sensitive retained artifacts.
- Docs must distinguish allowlisted HTTP(S), open public HTTP(S), explicit non-HTTP services, and unsupported arbitrary egress.

### Steps
1. Write failing docs/example tests if docs include machine-readable config snippets that encode product behavior.
2. Create or refactor docs, for example:
   - `docs/design.md`,
   - `docs/configuration.md`,
   - `docs/networking.md`,
   - `docs/security.md`,
   - `docs/development.md`.
3. Mark `docs/mvp-design.md` and `docs/mvp-specs.md` as historical MVP planning docs or move their enduring content into the new docs.
4. Update README to link to the new docs and remove stale MVP-stage caveats that are no longer accurate.
5. Document AS-1 migration/compatibility behavior for existing configs.
6. Document opt-in integration test commands and rootless Docker diagnostics.

### Doc/code refs
- Current docs: `README.md`, `docs/mvp-design.md`, `docs/mvp-specs.md`, `workflows/changes/AS-1/design.md`.
- Examples/tests: `examples/agent-sandbox.yaml`, `tests/test_examples.py`, possible new docs snippet tests.
- CLI refs: `agent_sandbox/cli.py`.

### Constraints
- Do not overstate isolation; Docker is still not a perfect security boundary.
- Keep docs aligned with implemented behavior, not planned behavior.
- Avoid user-specific paths in repository docs except clearly labeled examples.

### Acceptance criteria
- README is a concise current usage guide, not an MVP planning document.
- Longer-lived docs describe architecture, config, networking, security, lifecycle, and development workflows.
- Historical MVP docs are clearly labeled or superseded.
- Config snippets in docs/examples pass validation tests where practical.
- Docs clearly state that logs/sessions may contain secrets.

---

## Task 23: Built-in public HTTP(S) profile - DONE

### Goals
- Resolve the AS-1 open decision about exposing open public HTTP(S) as a reusable built-in profile.
- Let users opt into public HTTP(S) proxy mode without repeating the full `network.http` block.

### Requirements
- Add a bundled `public-http` profile that sets `network.http.mode: open` and keeps private/local destination denial enabled.
- Keep the profile optional and never selected implicitly.
- Document that `public-http` must not be combined with allowlist profiles or non-empty `http_allowlist` entries.

### Acceptance criteria
- Built-in profile loading includes `public-http`.
- Selecting `public-http` normalizes the effective config to open public HTTP(S) with `deny_private: true`.
- Package metadata includes the new profile file.
- README and networking/configuration docs mention the profile and its compatibility constraint.

## AS-1 suggested delivery order

1. Task 15: AS-1 network policy config model and validation
2. Task 16: Docker network primitives for internal and egress networks
3. Task 17: Proxy engine and policy rendering for public HTTP(S) with private CIDR denial
4. Task 18: Dual-network resource planner for proxy and service sidecars
5. Task 19: Lifecycle orchestration for AS-1 topology and cleanup
6. Task 20: Opt-in Docker integration tests for enforced egress
7. Task 21: User-facing sample project for public HTTP(S), no LAN, workspace-only access
8. Task 22: Refactor MVP docs into longer-lived product documentation

## AS-1 open decisions to resolve before/during implementation

- Whether to replace Tinyproxy entirely with Squid or support both engines during migration.
- Which Squid image/container assets to use and how to keep them rootless/non-root friendly.
- Whether `network.http.mode: open` should be exposed as a built-in profile such as `public-http` or require direct config.
- Whether explicit service rules should require an additional `allow_private: true` when targeting RFC1918/private addresses.
- Whether DNS lookup leakage from the main container on the internal Docker network needs additional mitigation.
