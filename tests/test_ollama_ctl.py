import subprocess

from akshaya import cli_robot, config, ollama_ctl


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
    from akshaya.cli import build_parser

    p = build_parser()
    assert p.parse_args(["start", "--no-robot"]).no_robot is True
    assert p.parse_args(["stop"]).cmd == "stop"
