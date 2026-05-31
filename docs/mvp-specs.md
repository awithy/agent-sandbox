# agent-sandbox MVP Specifications

> **Historical planning document:** this file records the original MVP specifications. Current product documentation lives in [`design.md`](design.md), [`configuration.md`](configuration.md), [`networking.md`](networking.md), [`security.md`](security.md), [`lifecycle.md`](lifecycle.md), and [`development.md`](development.md).

## 1. Purpose

`agent-sandbox` provides isolated local environments for running the pi coding agent. The MVP focuses on practical isolation, controlled network access, reproducible sandbox configuration, and auditable execution history for both interactive and automated pi workflows.

The system should make it easy for a single host user to create, run, attach to, stop, and remove sandboxes while minimizing risk to the host machine and host secrets.

## 2. MVP scope

The MVP must support:

- Docker-based sandbox environments.
- Rootless Docker as the assumed runtime model.
- Non-root execution inside sandbox containers.
- Interactive pi use through tmux.
- Host-side command-line management.
- Multiple concurrent sandboxes.
- Persistent sandbox workspaces and pi session history.
- Ephemeral/batch sandbox runs for automation.
- Copied pi credentials/configuration from the host user.
- Controlled outbound HTTP/HTTPS access through allowlists.
- Explicit access rules for non-HTTP network services.
- Configurable host path mounts.
- Named profiles for reusable policy/configuration.
- Audit artifacts and retention behavior.

The MVP does not need to support:

- Multi-user host access.
- SSH access into sandboxes.
- Inter-sandbox messaging.
- Strong adversarial isolation beyond practical rootless Docker hardening.
- Fine-grained CPU/memory/disk resource limits. These are post-MVP.

## 3. Target users and execution modes

### 3.1 Primary user model

The MVP targets a single Unix host user who owns:

- the `agent-sandbox` configuration,
- the Docker runtime context,
- pi credentials,
- sandbox state,
- sandbox logs, and
- sandbox lifecycle operations.

The design should not prevent future multi-user support, but multi-user access control is out of scope for the MVP.

### 3.2 Interactive mode

Interactive sandboxes are long-lived or reusable environments where the user can attach to a tmux session and operate pi directly.

An interactive sandbox must support:

- creating a named sandbox,
- starting and stopping it,
- attaching to a tmux session,
- preserving workspace state across restarts,
- preserving pi session history across restarts, and
- running multiple named sandboxes concurrently.

### 3.3 Ephemeral/batch mode

Ephemeral sandboxes are intended for one-off or scheduled agent runs, such as systemd timers.

An ephemeral run must support:

- creating an isolated run environment,
- applying configured mounts, profiles, credentials, and network policy,
- running a specified command or pi prompt,
- collecting audit artifacts,
- returning the command exit status,
- shutting down automatically after completion, and
- retaining run artifacts according to the retention policy.

Ephemeral runs should be suitable for unattended use.

## 4. Security and isolation requirements

### 4.1 Threat model

The MVP is intended to:

- prevent accidental damage to the host,
- isolate untrusted model-generated commands,
- reduce exposure of host secrets,
- prevent unrestricted host filesystem access,
- prevent unrestricted outbound network access, and
- provide useful auditability of agent activity.

The MVP is not intended to provide perfect containment against a determined attacker or a container escape vulnerability.

### 4.2 Container privilege requirements

Sandbox containers must:

- run as a non-root user,
- avoid privileged container mode,
- avoid host PID, host network, and host user namespace sharing,
- avoid mounting the Docker socket,
- drop unnecessary Linux capabilities,
- prevent privilege escalation where supported, and
- expose only explicitly configured host filesystem paths.

### 4.3 Host secret protection

The sandbox must not live-mount the host user's entire home directory or entire pi configuration directory.

Pi credentials/configuration needed for authentication should be copied into sandbox-specific state. The sandbox should be allowed to mutate its own copy without directly modifying the host's original credential files.

If sandbox-side pi credentials change, any propagation back to the host must be explicit or clearly controlled by configuration. The default should favor protecting the host credential source.

### 4.4 Filesystem access

Sandboxes must only access host paths that are explicitly configured.

Each configured host path mount must specify:

- source path,
- target path inside the sandbox,
- read-only or read-write mode.

Read-only access should be available for reference material. Read-write access should be available for active workspaces.

The system should not assume a single workspace mount. A sandbox may need multiple mounted paths.

## 5. pi-specific requirements

### 5.1 pi installation

Each sandbox must include pi and its runtime prerequisites, including Node.js.

### 5.2 pi authentication

The MVP must support pi authentication based on credentials already configured by the host user. This includes subscription OAuth-based credentials and API-key-based credentials.

The host user is responsible for configuring pi authentication on the host before creating or running sandboxes.

### 5.3 pi credential copying

Pi authentication material should be copied from the host user's pi configuration into sandbox-specific state at sandbox creation or run start.

The system should preserve flexibility for future improvements, including selective credential copying or controlled write-back.

### 5.4 pi sessions

Pi session history is valuable and must be persisted independently of transient container lifetime.

The system must support:

- persistent session history for named interactive sandboxes,
- retained session history for ephemeral runs,
- clear association between sessions and the sandbox/run that produced them,
- inspection or retrieval of session artifacts from the host, and
- cleanup according to the retention policy.

## 6. tmux requirements

Interactive sandboxes must run tmux inside the container.

The host CLI must provide a way to attach to the sandbox's tmux session. SSH is not required for the MVP.

The tmux environment should be compatible with pi's interactive terminal behavior, including modified key handling where practical.

## 7. Network access requirements

### 7.1 Default network posture

Sandbox containers should not have unrestricted outbound network access.

HTTP/HTTPS traffic must be routed through a controlled proxy that enforces allowlisted destinations. Network policy must be configurable per sandbox.

### 7.2 HTTP/HTTPS allowlisting

The MVP must support HTTP/HTTPS destination allowlists composed from:

- common/global allowlist entries,
- named profiles, and
- sandbox-specific entries.

The effective allowlist for each sandbox or run must be auditable.

The MVP should initially support Tinyproxy for HTTP/HTTPS proxying. Migration to a more advanced proxy may be considered later if requirements exceed Tinyproxy's capabilities.

### 7.3 Provider API profiles

The MVP must include or support profiles for commonly used pi model providers, especially:

- OpenAI API access,
- OpenAI subscription/OAuth-related access where needed,
- Anthropic API access,
- Anthropic subscription/OAuth-related access where needed.

Provider profiles should be easy to modify as provider endpoint requirements change.

### 7.4 Development network profiles

The MVP should support reusable development profiles for common package and source retrieval needs, such as:

- npm package access,
- GitHub access,
- language/toolchain download endpoints.

These profiles should be optional and not implicitly granted to every sandbox unless configured.

### 7.5 Non-HTTP network services

Some workflows need access to services other than HTTP/HTTPS, such as databases.

The MVP must provide a way to explicitly allow access to non-HTTP TCP services. Each allowed service should specify:

- a human-readable name,
- target host,
- target port,
- sandbox-visible endpoint or port,
- whether the service is enabled for a given sandbox or profile.

Non-HTTP access should be narrow and explicit. A sandbox should not receive broad access to arbitrary networks merely because it needs one database or service.

### 7.6 Sandbox-to-sandbox communication

Sandboxes should not be able to communicate with each other by default.

Inter-sandbox messaging or coordination is out of scope for the MVP.

## 8. Configuration requirements

### 8.1 Configuration format

The MVP should use a human-readable configuration file format. YAML is preferred.

The system should support:

- project-local configuration, and
- optional host-user default configuration.

Project-local configuration should be able to override or extend host-user defaults.

### 8.2 Sandbox definitions

A sandbox definition should be able to specify:

- sandbox name,
- selected profiles,
- workspace and mounted paths,
- network allowlist additions,
- non-HTTP service access,
- pi credential/session behavior,
- image or environment requirements,
- environment variables, and
- retention/audit preferences where relevant.

### 8.3 Profiles

Profiles should provide reusable configuration fragments.

Profiles may include:

- HTTP/HTTPS allowlist entries,
- non-HTTP service access rules,
- package/tooling requirements,
- environment defaults, and
- other reusable sandbox settings.

A sandbox should be able to select multiple profiles. The system must define deterministic merging behavior for common configuration, selected profiles, and sandbox-specific overrides.

### 8.4 Effective configuration

For every created sandbox or ephemeral run, the system must retain an effective configuration record that describes the actual policy and settings used.

The effective configuration should include, at minimum:

- selected profiles,
- configured mounts,
- effective HTTP/HTTPS allowlist,
- effective non-HTTP service access,
- pi session location or identifier,
- credential handling mode,
- environment identity/version information where available, and
- retention policy applied.

## 9. Package and tool installation requirements

### 9.1 Need for custom environments

Sandboxes must support workflows that require additional packages and tools beyond pi, Node.js, and tmux.

This includes both system packages and language-specific packages.

### 9.2 Runtime privilege posture

The active pi agent should not receive unrestricted root or sudo access by default.

The system should support custom sandbox environments without requiring the interactive agent process to run as root.

### 9.3 Environment customization

The MVP should provide a way to select or define base environments with additional tools installed.

A sandbox should be able to express environment needs such as:

- apt packages,
- global npm packages,
- language toolchains,
- database clients,
- project-specific setup steps.

The exact environment construction mechanism is an implementation detail and is not specified here.

## 10. Lifecycle requirements

### 10.1 Named sandbox lifecycle

The MVP must provide lifecycle operations for named sandboxes:

- initialize project/user state,
- create sandbox,
- start sandbox,
- attach to sandbox,
- stop sandbox,
- remove sandbox,
- list sandboxes,
- inspect sandbox status,
- view logs,
- view or locate pi sessions.

### 10.2 Ephemeral run lifecycle

The MVP must support a single command that runs an ephemeral sandbox task from beginning to end.

The run should:

- prepare state,
- apply configuration,
- start required network controls,
- run the requested command,
- collect artifacts,
- stop runtime resources,
- return an exit status,
- leave retained artifacts available for inspection.

### 10.3 Multiple concurrent sandboxes

The MVP must support multiple named sandboxes or ephemeral runs operating at the same time, provided their names/resources do not conflict.

Each sandbox or run must have isolated state, logs, network policy, and pi session artifacts.

## 11. Audit and logging requirements

### 11.1 Required audit artifacts

The MVP must retain useful artifacts for each sandbox/run, including:

- effective configuration,
- sandbox lifecycle events,
- container or process logs,
- tmux output logs where applicable,
- pi session files,
- HTTP/HTTPS proxy access logs,
- non-HTTP service access logs where available,
- run command and exit status for ephemeral runs.

### 11.2 Secret handling in logs

Logs and session files may contain sensitive information. The system should document this clearly.

The MVP should avoid intentionally logging secrets where practical, but users should assume retained artifacts may contain sensitive data.

### 11.3 Retention policy

The default retention period for logs and run artifacts should be 30 days.

The MVP must provide a way to prune retained artifacts according to the configured retention policy.

The system should preserve enough metadata to determine when artifacts are eligible for deletion.

## 12. Command-line interface requirements

The MVP must provide a host-side command-line interface.

The CLI should support, at minimum:

- initialization,
- sandbox creation,
- sandbox start/stop/removal,
- sandbox attachment,
- sandbox listing/status,
- ephemeral run execution,
- log access,
- pi session access,
- credential export/write-back controls if supported,
- pruning retained artifacts.

The CLI should be suitable for both interactive terminal use and unattended automation.

## 13. Defaults

Recommended MVP defaults:

- rootless Docker runtime assumption,
- no SSH access,
- non-root sandbox user,
- no Docker socket mount,
- no unrestricted host home mount,
- copied pi credentials,
- persistent pi sessions,
- no sandbox-to-sandbox communication,
- HTTP/HTTPS through allowlisted proxy only,
- explicit non-HTTP service access only,
- 30-day retention for logs and artifacts,
- host path mounts must be explicitly configured.

## 14. Post-MVP candidates

The following are intentionally deferred beyond the MVP:

- SSH-based access for users without Docker privileges.
- Multi-host or multi-user operation.
- CPU, memory, PID, and disk quota management.
- Stronger sandbox isolation using alternatives such as gVisor, Kata Containers, or microVMs.
- More advanced network policy engines.
- Richer UI for session browsing and audit review.
- Inter-sandbox messaging or coordination.
- Centralized audit/event storage.
- Fine-grained pi tool permission mediation.
