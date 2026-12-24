"""The approval queue: nothing is written to your accounts until you press Yes.

A card is a proposed action (add a hackathon, create a task, draft a reply...). Cards are
deduplicated by a key, so a hackathon you said No to never comes back. Your Yes/No history
is kept as `decisions` so ranking can learn your taste.
"""

from __future__ import annotations

import json
import re
import secrets
import sqlite3
import threading
import time

from amrit.redact import redact_obj

_SCHEMA = """
CREATE TABLE IF NOT EXISTS cards (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    kind       TEXT NOT NULL,
    title      TEXT NOT NULL,
    payload    TEXT NOT NULL,
    status     TEXT NOT NULL DEFAULT 'pending',
    dedupe     TEXT UNIQUE,
    score      REAL NOT NULL DEFAULT 0,
    nonce      TEXT NOT NULL,
    created    REAL NOT NULL,
    decided    REAL,
    decided_by TEXT,
    result     TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_cards_status ON cards(status);
"""

STATUSES = ("pending", "approved", "rejected", "done", "partial", "failed", "expired",
            "skipped")  # skipped = scored too low; kept so it isn't re-ranked every day


def dedupe_key(kind: str, *parts: str) -> str:
    norm = [re.sub(r"[^a-z0-9]+", "", (p or "").lower()) for p in parts]
    return kind + ":" + ":".join(norm)


class Approvals:
    def __init__(self, db: sqlite3.Connection, lock: threading.Lock):
        self._db = db
        self._lock = lock
        self.on_add = None   # called with each new card id (phone chat)
        with self._lock, self._db:
            self._db.executescript(_SCHEMA)

    def add(self, kind: str, title: str, payload: dict, dedupe: str | None = None,
            score: float = 0) -> int | None:
        """Returns the new card id, or None when the same card already exists (any status)."""
        with self._lock, self._db:
            try:
                cur = self._db.execute(
                    "INSERT INTO cards (kind, title, payload, dedupe, score, nonce, created)"
                    " VALUES (?,?,?,?,?,?,?)",
                    (kind, title[:200], json.dumps(redact_obj(payload)), dedupe, score,
                     secrets.token_urlsafe(9), time.time()))
            except sqlite3.IntegrityError:
                return None
            cid = int(cur.lastrowid)
        if self.on_add:
            self.on_add(cid)
        return cid

    def exists(self, dedupe: str) -> bool:
        with self._lock:
            return self._db.execute("SELECT 1 FROM cards WHERE dedupe=?", (dedupe,)).fetchone() \
                is not None

    def get(self, card_id: int) -> dict | None:
        with self._lock:
            r = self._db.execute("SELECT * FROM cards WHERE id=?", (card_id,)).fetchone()
        return _row(r) if r else None

    def list(self, status: str | None = "pending", limit: int = 50) -> list[dict]:
        sql, args = "SELECT * FROM cards", []
        if status:
            sql += " WHERE status=?"
            args.append(status)
        sql += " ORDER BY score DESC, id DESC" if status == "pending" else " ORDER BY id DESC"
        sql += " LIMIT ?"
        args.append(limit)
        with self._lock:
            rows = self._db.execute(sql, args).fetchall()
        return [_row(r) for r in rows]

    def pending_count(self) -> int:
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM cards WHERE status='pending'"
                                    ).fetchone()[0]

    def decide(self, card_id: int, yes: bool, by: str) -> dict:
        """pending -> approved/rejected. Raises ValueError if the card isn't pending."""
        with self._lock, self._db:
            n = self._db.execute(
                "UPDATE cards SET status=?, decided=?, decided_by=? WHERE id=? AND status='pending'",
                ("approved" if yes else "rejected", time.time(), by, card_id)).rowcount
        if not n:
            card = self.get(card_id)
            raise ValueError("no such card" if card is None else f"card #{card_id} is {card['status']}")
        return self.get(card_id)

    def finish(self, card_id: int, status: str, result: str) -> None:
        assert status in STATUSES
        with self._lock, self._db:
            self._db.execute("UPDATE cards SET status=?, result=? WHERE id=?",
                             (status, result[:2000], card_id))

    def expire_old(self, days: int = 14) -> int:
        with self._lock, self._db:
            return self._db.execute(
                "UPDATE cards SET status='expired' WHERE status='pending' AND created < ?",
                (time.time() - days * 86400,)).rowcount

    def expire_past_deadline(self, today: str, kinds: tuple[str, ...] = ("hackathon",)) -> list[str]:
        """Close waiting cards whose deadline (YYYY-MM-DD) is before `today` (the deadline day
        itself still counts). Returns their titles. They keep their dedupe key, so the scout
        never brings the same one back."""
        with self._lock, self._db:
            rows = self._db.execute(
                "SELECT id, title, payload FROM cards WHERE status='pending' AND kind IN (%s)"
                % ",".join("?" * len(kinds)), kinds).fetchall()
            gone = []
            for cid, title, payload in rows:
                try:
                    deadline = str(json.loads(payload).get("deadline") or "")[:10]
                except (ValueError, AttributeError):
                    continue
                if len(deadline) == 10 and deadline[4] == "-" and deadline < today:
                    self._db.execute(
                        "UPDATE cards SET status='expired', decided=?, decided_by='deadline', "
                        "result=? WHERE id=? AND status='pending'",
                        (time.time(), f"deadline {deadline} passed", cid))
                    gone.append(title)
            return gone

    def decisions(self, kind: str, limit: int = 15) -> list[dict]:
        """Recent Yes/No answers, newest first: the taste signal for ranking."""
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM cards WHERE kind=? AND decided IS NOT NULL"
                " ORDER BY decided DESC LIMIT ?", (kind, limit)).fetchall()
        return [_row(r) for r in rows]


def _row(r) -> dict:
    d = dict(r)
    d["payload"] = json.loads(d["payload"])
    return d
