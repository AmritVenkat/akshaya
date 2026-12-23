import subprocess

from amrit import cli_robot, config, ollama_ctl


def test_stop_quits_every_ollama_process(monkeypatch):
    calls = []
    monkeypatch.setattr(ollama_ctl.os, "name", "nt")
    monkeypatch.setattr(ollama_ctl, "running", lambda: True)
    monkeypatch.setattr(ollama_ctl.subprocess, "run",
                        lambda args, **kw: calls.append(args) or subprocess.CompletedProcess(args, 0))
    assert ollama_ctl.stop() == "stopped"
    killed = {a[-1] for a in calls}
    assert {"ollama app.exe", "ollama.exe"} <= killed


def test_start_skips_when_running(monkeypatch):
    monkeypatch.setattr(ollama_ctl, "running", lambda: True)
    monkeypatch.setattr(ollama_ctl.subprocess, "Popen",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("no launch")))
    assert ollama_ctl.start() == "already running"


def test_robot_stop_without_pid_file_is_a_no_op():
    config.ensure_home()
    cli_robot.robot_pid_path().unlink(missing_ok=True)
    assert cli_robot.robot_stop() is False


def test_cli_has_start_and_stop():
    from amrit.cli import build_parser

    p = build_parser()
    assert p.parse_args(["start", "--no-robot"]).no_robot is True
    assert p.parse_args(["stop"]).cmd == "stop"


def test_start_uses_desktop_app_and_flags(monkeypatch):
    from amrit import cli, desktop_ctl

    p = cli.build_parser()
    a = p.parse_args(["start", "--tray"])
    assert a.tray and not a.qt
    calls = []
    monkeypatch.setattr(cli, "daemon_start", lambda: 0)
    monkeypatch.setattr(cli.client, "call", lambda *a, **k: _done({"on": False}))
    monkeypatch.setattr(desktop_ctl, "launch", lambda hidden=False: calls.append(hidden) or "exe")
    assert cli.start_cmd(False, False, True) == 0 and calls == [True]


async def _done(v):
    return v


def test_find_exe_prefers_env(tmp_path, monkeypatch):
    from amrit import desktop_ctl

    exe = tmp_path / "amrit-desktop.exe"
    exe.write_bytes(b"")
    monkeypatch.setenv("AMRIT_DESKTOP", str(exe))
    assert desktop_ctl.find_exe() == exe
