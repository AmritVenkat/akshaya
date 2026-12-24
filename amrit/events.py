"""The event log: every step Amrit takes becomes one event.

Each event is written twice:
  * SQLite `events` table, for querying (amrit log --since today --type model_call)
  * a daily JSONL file in ~/.amrit/logs/YYYY-MM-DD.jsonl, for reading and grepping

Everything is redacted before it is written. Live subscribers (amrit watch) get
each event as it happens.
"""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from amrit.redact import redact, redact_obj

EVENT_TYPES = {
    "user_input",
    "plan",
    "model_call",
    "tool_call",
    "tool_result",
    "approval_requested",
    "approval_answer",
    "file_read",
    "file_write",
    "notify",
    "error",
    "system",
    "agent_hook",
}

TRIGGERS = {"you", "voice", "schedule", "robot", "system", "phone", "recipe", "job", "app"}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    t       REAL NOT NULL,
    trigger TEXT NOT NULL,
    label   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    t       REAL NOT NULL,
    ts      TEXT NOT NULL,
    run_id  INTEGER,
    trigger TEXT NOT NULL,
    type    TEXT NOT NULL,
    summary TEXT NOT NULL,
    ok      INTEGER NOT NULL,
    data    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_t ON events(t);
CREATE INDEX IF NOT EXISTS idx_events_run ON events(run_id);
CREATE INDEX IF NOT EXISTS idx_events_type ON events(type);
"""


class EventLog:
    def __init__(self, db_path: Path, logs_dir: Path):
        self.db_path = Path(db_path)
        self.logs_dir = Path(logs_dir)
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.db_path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(_SCHEMA)
        self._lock = threading.Lock()
        self._subs: set[asyncio.Queue] = set()

    def close(self) -> None:
        self._db.close()

    # ---- writing -------------------------------------------------------

    def new_run(self, trigger: str, label: str) -> int:
        trigger = trigger if trigger in TRIGGERS else "system"
        with self._lock, self._db:
            cur = self._db.execute(
                "INSERT INTO runs (t, trigger, label) VALUES (?, ?, ?)",
                (time.time(), trigger, redact(label)[:200]),
            )
            return int(cur.lastrowid)

    def emit(
        self,
        type: str,
        summary: str,
        *,
        run_id: int | None = None,
        trigger: str = "system",
        ok: bool = True,
        **data: Any,
    ) -> dict:
        if type not in EVENT_TYPES:
            raise ValueError(f"unknown event type: {type}")
        now = time.time()
        event = {
            "ts": datetime.fromtimestamp(now).astimezone().isoformat(timespec="seconds"),
            "run_id": run_id,
            "trigger": trigger if trigger in TRIGGERS else "system",
            "type": type,
            "summary": redact(summary),
            "ok": ok,
            "data": redact_obj(data),
        }
        data_json = json.dumps(event["data"], ensure_ascii=False, default=str)
        with self._lock:
            with self._db:
                cur = self._db.execute(
                    "INSERT INTO events (t, ts, run_id, trigger, type, summary, ok, data)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (now, event["ts"], run_id, event["trigger"], type, event["summary"],
                     int(ok), data_json),
                )
            event["id"] = int(cur.lastrowid)
            day_file = self.logs_dir / f"{datetime.fromtimestamp(now):%Y-%m-%d}.jsonl"
            with open(day_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")
        for q in list(self._subs):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass  # a slow watcher must never block Amrit
        return event

    # ---- live feed -----------------------------------------------------

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=1000)
        self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subs.discard(q)

    # ---- reading -------------------------------------------------------

    def query(
        self,
        since: str | None = None,
        type: str | None = None,
        run: int | None = None,
        limit: int = 200,
    ) -> list[dict]:
        sql = "SELECT * FROM events WHERE 1=1"
        args: list[Any] = []
        if since:
            sql += " AND t >= ?"
            args.append(parse_since(since))
        if type:
            sql += " AND type = ?"
            args.append(type)
        if run is not None:
            sql += " AND run_id = ?"
            args.append(run)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(int(limit))
        with self._lock:
            rows = self._db.execute(sql, args).fetchall()
        out = []
        for r in reversed(rows):
            out.append({
                "id": r["id"], "ts": r["ts"], "run_id": r["run_id"], "trigger": r["trigger"],
                "type": r["type"], "summary": r["summary"], "ok": bool(r["ok"]),
                "data": json.loads(r["data"]),
            })
        return out

    def tokens_today(self) -> dict[tuple[str, str], int]:
        """(provider, key_label) -> tokens used since local midnight."""
        sql = ("SELECT json_extract(data,'$.provider') p, json_extract(data,'$.key_label') k,"
               " SUM(COALESCE(json_extract(data,'$.prompt_tokens'),0)"
               " + COALESCE(json_extract(data,'$.output_tokens'),0)) n"
               " FROM events WHERE type='model_call' AND t >= ? GROUP BY p, k")
        with self._lock:
            rows = self._db.execute(sql, (parse_since("today"),)).fetchall()
        return {(r["p"], r["k"]): int(r["n"] or 0) for r in rows}

    def prune(self, retention_days: int) -> int:
        """Delete events and JSONL files older than retention_days. Returns rows deleted."""
        cutoff = time.time() - retention_days * 86400
        with self._lock, self._db:
            n = self._db.execute("DELETE FROM events WHERE t < ?", (cutoff,)).rowcount
            self._db.execute("DELETE FROM runs WHERE t < ?", (cutoff,))
        cutoff_day = (datetime.now() - timedelta(days=retention_days)).strftime("%Y-%m-%d")
        for f in self.logs_dir.glob("*.jsonl"):
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", f.stem) and f.stem < cutoff_day:
                f.unlink(missing_ok=True)
        return n


def parse_since(since: str) -> float:
    """'today', '2h', '30m', '7d', or an ISO date like 2026-12-18 -> unix time."""
    s = since.strip().lower()
    now = datetime.now()
    if s == "today":
        return now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    if s == "yesterday":
        d = now - timedelta(days=1)
        return d.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    m = re.fullmatch(r"(\d+)\s*([mhd])", s)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        secs = {"m": 60, "h": 3600, "d": 86400}[unit] * n
        return time.time() - secs
    try:
        return datetime.fromisoformat(since).timestamp()
    except ValueError as e:
        raise ValueError(
            f"can't read --since {since!r}; use today, yesterday, 30m, 2h, 7d or 2026-12-18"
        ) from e
