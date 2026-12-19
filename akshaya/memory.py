"""What Akshaya knows about you. All of it is visible and editable with `akshaya memory`.

  facts      : profile, goals, skills, routines, preferences, notes
  summaries  : short rolling notes of past chats (never full transcripts)
  projects   : filled by the repo scanner (akshaya/projects.py)
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from datetime import datetime

from akshaya.redact import redact

KINDS = ("profile", "goal", "skill", "routine", "preference", "note")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS facts (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    kind    TEXT NOT NULL,
    text    TEXT NOT NULL,
    source  TEXT NOT NULL DEFAULT 'you',
    created REAL NOT NULL,
    updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS summaries (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    t      REAL NOT NULL,
    run_id INTEGER,
    text   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS projects (
    path            TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    stack           TEXT NOT NULL DEFAULT '[]',
    branch          TEXT NOT NULL DEFAULT '',
    remote          TEXT NOT NULL DEFAULT '',
    last_commit_t   REAL NOT NULL DEFAULT 0,
    last_commit_msg TEXT NOT NULL DEFAULT '',
    commits         INTEGER NOT NULL DEFAULT 0,
    dirty           INTEGER NOT NULL DEFAULT 0,
    todos           INTEGER NOT NULL DEFAULT 0,
    readme          TEXT NOT NULL DEFAULT '',
    scanned_t       REAL NOT NULL
);
"""


class Memory:
    def __init__(self, db: sqlite3.Connection, lock: threading.Lock):
        self._db = db
        self._lock = lock
        with self._lock, self._db:
            self._db.executescript(_SCHEMA)
            self._db.execute("CREATE TABLE IF NOT EXISTS private_outputs"
                             " (h TEXT PRIMARY KEY, t REAL NOT NULL)")
            cols = {r[1] for r in self._db.execute("PRAGMA table_info(summaries)")}
            if "private" not in cols:
                self._db.execute("ALTER TABLE summaries ADD COLUMN private INTEGER NOT NULL"
                                 " DEFAULT 0")

    # ---- replies made from private data --------------------------------------

    def mark_private(self, h: str) -> None:
        with self._lock, self._db:
            self._db.execute("INSERT OR REPLACE INTO private_outputs (h, t) VALUES (?, ?)",
                             (h, time.time()))
            self._db.execute("DELETE FROM private_outputs WHERE t < ?",
                             (time.time() - 30 * 86400,))

    def is_private(self, h: str) -> bool:
        with self._lock:
            return self._db.execute("SELECT 1 FROM private_outputs WHERE h = ?",
                                    (h,)).fetchone() is not None

    # ---- facts ---------------------------------------------------------

    def add_fact(self, kind: str, text: str, source: str = "you") -> int:
        kind = kind.lower()
        if kind not in KINDS:
            raise ValueError(f"kind must be one of: {', '.join(KINDS)}")
        text = redact(text.strip())
        if not text:
            raise ValueError("empty fact")
        now = time.time()
        with self._lock, self._db:
            cur = self._db.execute(
                "INSERT INTO facts (kind, text, source, created, updated) VALUES (?,?,?,?,?)",
                (kind, text, source, now, now))
            return int(cur.lastrowid)

    def facts(self, kind: str | None = None) -> list[dict]:
        sql, args = "SELECT * FROM facts", ()
        if kind:
            sql, args = sql + " WHERE kind=?", (kind,)
        with self._lock:
            rows = self._db.execute(sql + " ORDER BY kind, id", args).fetchall()
        return [dict(r) for r in rows]

    def similar_fact(self, text: str) -> dict | None:
        """An existing fact that says nearly the same thing (word overlap), if any."""
        words = set(re.findall(r"[a-z0-9]+", text.lower()))
        if not words:
            return None
        for f in self.facts():
            fw = set(re.findall(r"[a-z0-9]+", f["text"].lower()))
            if fw and len(words & fw) / len(words | fw) >= 0.6:
                return f
        return None

    def auto_count(self) -> int:
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM facts WHERE source='auto'").fetchone()[0]

    def edit_fact(self, fact_id: int, text: str) -> bool:
        with self._lock, self._db:
            return self._db.execute("UPDATE facts SET text=?, updated=? WHERE id=?",
                                    (redact(text.strip()), time.time(), fact_id)).rowcount > 0

    def remove_fact(self, fact_id: int) -> bool:
        with self._lock, self._db:
            return self._db.execute("DELETE FROM facts WHERE id=?", (fact_id,)).rowcount > 0

    # ---- summaries -----------------------------------------------------

    def add_summary(self, text: str, run_id: int | None = None, private: bool = False) -> int:
        with self._lock, self._db:
            cur = self._db.execute(
                "INSERT INTO summaries (t, run_id, text, private) VALUES (?,?,?,?)",
                (time.time(), run_id, redact(text.strip())[:2000], int(private)))
            return int(cur.lastrowid)

    def summaries(self, n: int = 5, include_private: bool = True) -> list[dict]:
        where = "" if include_private else " WHERE private = 0"
        with self._lock:
            rows = self._db.execute(f"SELECT * FROM summaries{where} ORDER BY id DESC LIMIT ?",
                                    (n,)).fetchall()
        return [dict(r) for r in reversed(rows)]

    def remove_summary(self, sid: int) -> bool:
        with self._lock, self._db:
            return self._db.execute("DELETE FROM summaries WHERE id=?", (sid,)).rowcount > 0

    # ---- projects ------------------------------------------------------

    def upsert_project(self, p: dict) -> None:
        p = {k: v for k, v in p.items() if k != "skipped"}
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO projects (path, name, stack, branch, remote, last_commit_t,"
                " last_commit_msg, commits, dirty, todos, readme, scanned_t)"
                " VALUES (:path,:name,:stack,:branch,:remote,:last_commit_t,:last_commit_msg,"
                " :commits,:dirty,:todos,:readme,:scanned_t)"
                " ON CONFLICT(path) DO UPDATE SET name=excluded.name, stack=excluded.stack,"
                " branch=excluded.branch, remote=excluded.remote,"
                " last_commit_t=excluded.last_commit_t, last_commit_msg=excluded.last_commit_msg,"
                " commits=excluded.commits, dirty=excluded.dirty, todos=excluded.todos,"
                " readme=excluded.readme, scanned_t=excluded.scanned_t",
                {**p, "stack": json.dumps(p.get("stack", [])), "scanned_t": time.time()})

    def remove_missing_projects(self, keep: set[str]) -> None:
        with self._lock, self._db:
            for (path,) in self._db.execute("SELECT path FROM projects").fetchall():
                if path not in keep:
                    self._db.execute("DELETE FROM projects WHERE path=?", (path,))

    def projects(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM projects ORDER BY last_commit_t DESC").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["stack"] = json.loads(d["stack"])
            out.append(d)
        return out

    def find_projects(self, text: str) -> list[dict]:
        """Projects whose name appears in the text (e.g. 'what's left in my chat-app?')."""
        low = text.lower()
        hits = []
        for p in self.projects():
            name = p["name"].lower()
            variants = {name, name.replace("-", " "), name.replace("_", " ")}
            if any(len(v) >= 3 and v in low for v in variants):
                hits.append(p)
        return hits

    # ---- prompt context ------------------------------------------------

    def context_block(self, max_chars: int = 3500, include_private: bool = False) -> str:
        """Facts are the user's own words. Repo commit messages and chat summaries are
        not, so they go in an escaped <data> block."""
        parts: list[str] = []
        facts = self.facts()
        if facts:
            parts.append("What you know about the user (from `akshaya memory`):")
            for f in facts:
                parts.append(f"- [{f['kind']}] {f['text']}")
        projs = self.projects()[:15]
        data: list[str] = []
        if projs:
            data.append("The user's projects (git repos, most recent first):")
            for p in projs:
                age = _age(p["last_commit_t"])
                stack = ", ".join(p["stack"][:4]) or "unknown stack"
                flags = []
                if p["dirty"]:
                    flags.append(f"{p['dirty']} uncommitted")
                if p["todos"]:
                    flags.append(f"{p['todos']} TODOs")
                data.append(f"- {p['name']} ({stack}); last commit {age}: "
                             f"{p['last_commit_msg'][:60]}" + (f"; {', '.join(flags)}" if flags else ""))
        sums = self.summaries(3, include_private=include_private)
        if sums:
            data.append("Notes from recent conversations:")
            for s in sums:
                data.append(f"- {datetime.fromtimestamp(s['t']):%d %b}: {s['text'][:300]}")
        if data:
            from akshaya.untrusted import esc

            parts.append('\n<data source="memory">\n' + esc("\n".join(data)) + "\n</data>")
        text = "\n".join(parts)
        return text[:max_chars]


def _age(t: float) -> str:
    if not t:
        return "never"
    d = time.time() - t
    if d < 3600:
        return f"{int(d // 60)}m ago"
    if d < 86400:
        return f"{int(d // 3600)}h ago"
    return f"{int(d // 86400)}d ago"
