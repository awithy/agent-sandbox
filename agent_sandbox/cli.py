"""Command-line interface for agent-sandbox."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from typing import Any, Protocol, TextIO

from . import lifecycle, sessions
from .audit import AuditError
from .config import ConfigError
from .credentials import CredentialError
from .docker import DockerError
from .images import ImageError
from .network import NetworkError
from .state import StateError


class Dispatcher(Protocol):
    """Protocol implemented by command dispatchers."""

    def init(self, args: argparse.Namespace) -> int: ...

    def create(self, args: argparse.Namespace) -> int: ...

    def start(self, args: argparse.Namespace) -> int: ...

    def attach(self, args: argparse.Namespace) -> int: ...

    def stop(self, args: argparse.Namespace) -> int: ...

    def rm(self, args: argparse.Namespace) -> int: ...

    def list(self, args: argparse.Namespace) -> int: ...

    def status(self, args: argparse.Namespace) -> int: ...

    def run(self, args: argparse.Namespace) -> int: ...

    def logs(self, args: argparse.Namespace) -> int: ...

    def sessions(self, args: argparse.Namespace) -> int: ...

    def auth_export(self, args: argparse.Namespace) -> int: ...

    def prune(self, args: argparse.Namespace) -> int: ...


class DefaultDispatcher:
    """Thin CLI dispatcher that delegates command behavior to implementation modules."""

    def init(self, args: argparse.Namespace) -> int:
        return lifecycle.init()

    def create(self, args: argparse.Namespace) -> int:
        return lifecycle.create(args.name)

    def start(self, args: argparse.Namespace) -> int:
        return lifecycle.start(args.name)

    def attach(self, args: argparse.Namespace) -> int:
        return lifecycle.attach(args.name)

    def stop(self, args: argparse.Namespace) -> int:
        return lifecycle.stop(args.name)

    def rm(self, args: argparse.Namespace) -> int:
        return lifecycle.rm(args.name, delete_state=args.delete_state)

    def list(self, args: argparse.Namespace) -> int:
        return lifecycle.list_sandboxes()

    def status(self, args: argparse.Namespace) -> int:
        return lifecycle.status(args.name)

    def run(self, args: argparse.Namespace) -> int:
        return lifecycle.run(args.name, profiles=args.profile, command=args.command)

    def logs(self, args: argparse.Namespace) -> int:
        return lifecycle.logs(args.name_or_run)

    def sessions(self, args: argparse.Namespace) -> int:
        return sessions.list_sessions(args.name_or_run)

    def auth_export(self, args: argparse.Namespace) -> int:
        return lifecycle.auth_export(args.name)

    def prune(self, args: argparse.Namespace) -> int:
        return lifecycle.prune(dry_run=args.dry_run)


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level argument parser."""

    parser = argparse.ArgumentParser(
        prog="agent-sandbox",
        description="Manage isolated Docker-based sandboxes for the pi coding agent.",
        epilog=(
            "MVP commands:\n"
            "  init\n"
            "  create NAME\n"
            "  start NAME\n"
            "  attach NAME\n"
            "  stop NAME\n"
            "  rm NAME\n"
            "  list\n"
            "  status NAME\n"
            "  run [NAME|--profile PROFILE] -- COMMAND...\n"
            "  logs NAME_OR_RUN\n"
            "  sessions NAME_OR_RUN\n"
            "  auth export NAME\n"
            "  prune"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.set_defaults(command_name=None)
    subparsers = parser.add_subparsers(dest="command_name", metavar="COMMAND")

    init_parser = subparsers.add_parser("init", help="initialize user configuration and state directories")
    init_parser.set_defaults(dispatch_name="init")

    create_parser = subparsers.add_parser("create", help="create a named sandbox")
    create_parser.add_argument("name", metavar="NAME")
    create_parser.set_defaults(dispatch_name="create")

    start_parser = subparsers.add_parser("start", help="start a named sandbox")
    start_parser.add_argument("name", metavar="NAME")
    start_parser.set_defaults(dispatch_name="start")

    attach_parser = subparsers.add_parser("attach", help="attach to a sandbox tmux session")
    attach_parser.add_argument("name", metavar="NAME")
    attach_parser.set_defaults(dispatch_name="attach")

    stop_parser = subparsers.add_parser("stop", help="stop a named sandbox")
    stop_parser.add_argument("name", metavar="NAME")
    stop_parser.set_defaults(dispatch_name="stop")

    rm_parser = subparsers.add_parser("rm", help="remove sandbox runtime resources")
    rm_parser.add_argument("name", metavar="NAME")
    rm_parser.add_argument(
        "--delete-state",
        action="store_true",
        help="also delete retained sandbox data and logs (credentials/sessions included)",
    )
    rm_parser.set_defaults(dispatch_name="rm")

    list_parser = subparsers.add_parser("list", help="list named sandboxes")
    list_parser.set_defaults(dispatch_name="list")

    status_parser = subparsers.add_parser("status", help="show sandbox status")
    status_parser.add_argument("name", metavar="NAME")
    status_parser.set_defaults(dispatch_name="status")

    run_parser = subparsers.add_parser(
        "run",
        help="run an ephemeral sandbox command",
        usage="%(prog)s [NAME] [--profile PROFILE] -- COMMAND...",
    )
    run_parser.add_argument("name", metavar="NAME", nargs="?", help="optional named sandbox/run configuration")
    run_parser.add_argument(
        "--profile",
        action="append",
        default=[],
        metavar="PROFILE",
        help="profile to apply; may be repeated",
    )
    run_parser.set_defaults(dispatch_name="run", command=[])

    logs_parser = subparsers.add_parser("logs", help="locate or display sandbox/run logs")
    logs_parser.add_argument("name_or_run", metavar="NAME_OR_RUN")
    logs_parser.set_defaults(dispatch_name="logs")

    sessions_parser = subparsers.add_parser("sessions", help="locate pi session artifacts")
    sessions_parser.add_argument("name_or_run", metavar="NAME_OR_RUN")
    sessions_parser.set_defaults(dispatch_name="sessions")

    auth_parser = subparsers.add_parser("auth", help="credential management commands")
    auth_subparsers = auth_parser.add_subparsers(dest="auth_command", metavar="AUTH_COMMAND")
    auth_export_parser = auth_subparsers.add_parser("export", help="export sandbox credential changes")
    auth_export_parser.add_argument("name", metavar="NAME")
    auth_export_parser.set_defaults(dispatch_name="auth_export")

    prune_parser = subparsers.add_parser("prune", help="prune retained artifacts according to policy")
    prune_parser.add_argument("--dry-run", action="store_true", help="show eligible artifacts without deleting them")
    prune_parser.set_defaults(dispatch_name="prune")

    return parser


def split_run_command(argv: Sequence[str] | None) -> tuple[Sequence[str] | None, list[str] | None]:
    """Split ``agent-sandbox run ... -- COMMAND`` before argparse processes it."""

    if argv is None:
        argv = sys.argv[1:]
    argv_list = list(argv)
    if not argv_list or argv_list[0] != "run" or "--" not in argv_list:
        return argv, None
    separator_index = argv_list.index("--")
    return argv_list[:separator_index], argv_list[separator_index + 1 :]


def normalize_args(args: argparse.Namespace, *, run_command: list[str] | None = None) -> argparse.Namespace:
    """Normalize parser quirks before dispatch."""

    if getattr(args, "dispatch_name", None) == "run" and run_command is not None:
        args.command = run_command
    return args


def dispatch(args: argparse.Namespace, dispatcher: Dispatcher) -> int:
    """Dispatch parsed CLI arguments to the selected command handler."""

    dispatch_name = getattr(args, "dispatch_name", None)
    if dispatch_name is None:
        raise ValueError("no command selected")
    handler = getattr(dispatcher, dispatch_name)
    return int(handler(args))


def main(
    argv: Sequence[str] | None = None,
    *,
    dispatcher: Dispatcher | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    """Run the CLI and return a process exit code."""

    del stdout  # argparse writes help to the process stdout by default.
    stderr = stderr or sys.stderr
    parser = build_parser()
    parse_argv, run_command = split_run_command(argv)
    args = normalize_args(parser.parse_args(parse_argv), run_command=run_command)

    if getattr(args, "dispatch_name", None) is None:
        parser.print_help()
        return 2

    active_dispatcher = dispatcher or DefaultDispatcher()
    try:
        return dispatch(args, active_dispatcher)
    except NotImplementedError as exc:
        message = str(exc) or f"{getattr(args, 'command_name', 'command')} is not implemented"
        print(f"agent-sandbox: {message}", file=stderr)
        return 2
    except (AuditError, ConfigError, CredentialError, DockerError, ImageError, NetworkError, StateError) as exc:
        print(f"agent-sandbox: {exc}", file=stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
