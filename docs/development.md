# Development and testing

## Local setup

```bash
python -m pip install -e .
agent-sandbox --help
```

Build the development base image before running Docker-backed commands:

```bash
docker build -f containers/Dockerfile.base -t agent-sandbox/base:latest containers
```

## Unit tests

Unit tests must not require Docker:

```bash
pytest
```

The core code is designed so config resolution, mount validation, Docker command rendering, network policy rendering, retention, and lifecycle orchestration are unit-testable with fake components.

## Opt-in Docker integration tests

Integration tests are marked `integration` and skipped unless explicitly enabled:

```bash
AGENT_SANDBOX_RUN_DOCKER_TESTS=1 pytest -m integration
```

Run them only on a suitable rootless Docker host. Useful diagnostics:

```bash
docker info
docker info --format '{{json .SecurityOptions}}'
docker run --rm hello-world
```

Integration tests and manual runs should clean containers and networks even on failure, but during development you can inspect resources with:

```bash
docker ps -a --filter label=org.agent-sandbox.kind
docker network ls --filter name=agent-sandbox-
```

## Documentation snippets

Machine-readable config snippets in README/product docs use HTML markers of the form:

~~~markdown
<!-- agent-sandbox-config: name -->
```yaml
...
```
~~~

`tests/test_docs.py` extracts selected snippets, writes them into temporary project directories, creates any documented workspace directories, and validates them through the same config resolver used by the CLI.

## Historical planning docs

`docs/mvp-design.md` and `docs/mvp-specs.md` remain in the repository for historical context. The current user-facing references are:

- [design.md](design.md)
- [configuration.md](configuration.md)
- [networking.md](networking.md)
- [security.md](security.md)
- [lifecycle.md](lifecycle.md)
- [development.md](development.md)
