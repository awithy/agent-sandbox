from __future__ import annotations

import pytest

from agent_sandbox import cli


class RecordingDispatcher:
    def __init__(self) -> None:
        self.calls: list[tuple[str, object]] = []

    def init(self, args):
        self.calls.append(("init", None))
        return 0

    def create(self, args):
        self.calls.append(("create", args.name))
        return 0

    def start(self, args):
        self.calls.append(("start", args.name))
        return 0

    def attach(self, args):
        self.calls.append(("attach", args.name))
        return 0

    def stop(self, args):
        self.calls.append(("stop", args.name))
        return 0

    def rm(self, args):
        self.calls.append(("rm", args.name))
        return 0

    def list(self, args):
        self.calls.append(("list", None))
        return 0

    def status(self, args):
        self.calls.append(("status", args.name))
        return 0

    def run(self, args):
        self.calls.append(("run", (args.name, tuple(args.profile), tuple(args.command))))
        return 17

    def logs(self, args):
        self.calls.append(("logs", args.name_or_run))
        return 0

    def sessions(self, args):
        self.calls.append(("sessions", args.name_or_run))
        return 0

    def auth_export(self, args):
        self.calls.append(("auth_export", args.name))
        return 0

    def prune(self, args):
        self.calls.append(("prune", None))
        return 0


def test_help_lists_mvp_commands(capsys):
    with pytest.raises(SystemExit) as excinfo:
        cli.build_parser().parse_args(["--help"])

    assert excinfo.value.code == 0
    help_text = capsys.readouterr().out
    expected = [
        "init",
        "create NAME",
        "start NAME",
        "attach NAME",
        "stop NAME",
        "rm NAME",
        "list",
        "status NAME",
        "run [NAME|--profile PROFILE] -- COMMAND...",
        "logs NAME_OR_RUN",
        "sessions NAME_OR_RUN",
        "auth export NAME",
        "prune",
    ]
    for command in expected:
        assert command in help_text


def test_dispatches_named_sandbox_command():
    dispatcher = RecordingDispatcher()

    exit_code = cli.main(["create", "dev"], dispatcher=dispatcher)

    assert exit_code == 0
    assert dispatcher.calls == [("create", "dev")]


def test_dispatches_run_command_and_propagates_exit_code():
    dispatcher = RecordingDispatcher()

    exit_code = cli.main(
        ["run", "dev", "--profile", "github", "--", "pi", "-p", "hello"],
        dispatcher=dispatcher,
    )

    assert exit_code == 17
    assert dispatcher.calls == [("run", ("dev", ("github",), ("pi", "-p", "hello")))]


def test_dispatches_auth_export_subcommand():
    dispatcher = RecordingDispatcher()

    exit_code = cli.main(["auth", "export", "dev"], dispatcher=dispatcher)

    assert exit_code == 0
    assert dispatcher.calls == [("auth_export", "dev")]


def test_default_init_creates_documented_roots(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))

    exit_code = cli.main(["init"])

    assert exit_code == 0
    assert (tmp_path / ".config" / "agent-sandbox").is_dir()
    assert (tmp_path / ".local" / "share" / "agent-sandbox").is_dir()
    assert (tmp_path / ".local" / "state" / "agent-sandbox").is_dir()


def test_default_handler_reports_not_implemented(capsys):
    exit_code = cli.main(["start", "dev"])

    assert exit_code == 2
    assert "start is not implemented yet" in capsys.readouterr().err
