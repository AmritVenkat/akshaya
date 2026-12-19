import json
import time

import pytest

from akshaya import config
from akshaya.events import EventLog, parse_since


def make_log():
    config.ensure_home()
    return EventLog(config.db_path(), config.logs_dir())


def test_emit_writes_sqlite_and_jsonl():
    log = make_log()
    run = log.new_run("you", "test")
    log.emit("user_input", "hi", run_id=run, trigger="you")
    log.emit("model_call", "ollama/llama", run_id=run, trigger="you", tokens=10)

    rows = log.query(run=run)
    assert [r["type"] for r in rows] == ["user_input", "model_call"]
    assert rows[1]["data"]["tokens"] == 10

    files = list(config.logs_dir().glob("*.jsonl"))
    assert len(files) == 1
    lines = [json.loads(x) for x in files[0].read_text(encoding="utf-8").splitlines()]
    assert lines[0]["summary"] == "hi"
    log.close()


def test_secrets_never_reach_disk():
    log = make_log()
    key = "gsk_" + "z" * 40
    log.emit("tool_call", f"called with {key}", api_key=key, note=f"k={key}")
    disk = "".join(f.read_text(encoding="utf-8") for f in config.logs_dir().glob("*.jsonl"))
    assert key not in disk
    assert key not in json.dumps(log.query())
    log.close()


def test_unknown_type_rejected():
    log = make_log()
    with pytest.raises(ValueError):
        log.emit("nonsense", "x")
    log.close()


def test_filters():
    log = make_log()
    log.emit("system", "a")
    log.emit("error", "b", ok=False)
    assert [e["summary"] for e in log.query(type="error")] == ["b"]
    assert len(log.query(since="today")) == 2
    log.close()


def test_parse_since():
    now = time.time()
    assert abs(parse_since("2h") - (now - 7200)) < 5
    assert parse_since("today") <= now
    with pytest.raises(ValueError):
        parse_since("whenever")
