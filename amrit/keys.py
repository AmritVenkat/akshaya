"""API key pool.

Secrets live only in the OS keyring (Windows Credential Manager on Windows).
SQLite holds labels, notes and cooldown state: never the key itself.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

SERVICE = "amrit-agent"
LEGACY_SERVICES = ("akshaya-agent", "buddy-agent")   # older names: read once, copied to SERVICE

PROVIDERS = {
    "groq": "Groq (fast chat, scoring)",
    "gemini": "Google Gemini (long context)",
    "tavily": "Tavily web search",
    "brave": "Brave web search",
    "github": "GitHub token (read-only)",
    "telegram": "Telegram bot token (phone chat)",
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS keys (
    provider       TEXT NOT NULL,
    label          TEXT NOT NULL,
    note           TEXT NOT NULL DEFAULT '',
    added          REAL NOT NULL,
    cooldown_until REAL NOT NULL DEFAULT 0,
    disabled       INTEGER NOT NULL DEFAULT 0,
    last_error     TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (provider, label)
);
"""


class SecretBackend(Protocol):
    def get_password(self, service: str, username: str) -> str | None: ...
    def set_password(self, service: str, username: str, password: str) -> None: ...
    def delete_password(self, service: str, username: str) -> None: ...


@dataclass
class KeyInfo:
    provider: str
    label: str
    note: str
    added: float
    cooldown_until: float
    disabled: bool
    last_error: str

    @property
    def available(self) -> bool:
        return not self.disabled and self.cooldown_until <= time.time()


class KeyStore:
    def __init__(self, db_path: Path, backend: SecretBackend | None = None):
        if backend is None:
            import keyring

            backend = keyring
        self.backend = backend
        self._db = sqlite3.connect(db_path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(_SCHEMA)
        self._lock = threading.Lock()

    def close(self) -> None:
        self._db.close()

    @staticmethod
    def _user(provider: str, label: str) -> str:
        return f"{provider}:{label}"

    def add(self, provider: str, label: str, secret: str, note: str = "") -> None:
        provider = provider.lower()
        if provider not in PROVIDERS:
            raise ValueError(f"unknown provider {provider!r}; use one of {', '.join(PROVIDERS)}")
        secret = secret.strip()
        if not secret:
            raise ValueError("empty key")
        if not label or ":" in label:
            raise ValueError("label must be non-empty and contain no ':'")
        self.backend.set_password(SERVICE, self._user(provider, label), secret)
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO keys (provider, label, note, added) VALUES (?, ?, ?, ?)"
                " ON CONFLICT(provider, label) DO UPDATE SET note=excluded.note,"
                " disabled=0, cooldown_until=0, last_error=''",
                (provider, label, note, time.time()),
            )

    def remove(self, provider: str, label: str) -> bool:
        for service in (SERVICE, *LEGACY_SERVICES):
            try:
                self.backend.delete_password(service, self._user(provider, label))
            except Exception:
                pass
        with self._lock, self._db:
            n = self._db.execute(
                "DELETE FROM keys WHERE provider=? AND label=?", (provider, label)
            ).rowcount
        return n > 0

    def list(self, provider: str | None = None) -> list[KeyInfo]:
        sql = "SELECT * FROM keys"
        args: tuple = ()
        if provider:
            sql += " WHERE provider=?"
            args = (provider,)
        sql += " ORDER BY provider, added"
        with self._lock:
            rows = self._db.execute(sql, args).fetchall()
        return [KeyInfo(r["provider"], r["label"], r["note"], r["added"], r["cooldown_until"],
                        bool(r["disabled"]), r["last_error"]) for r in rows]

    def secret(self, provider: str, label: str) -> str | None:
        user = self._user(provider, label)
        secret = self.backend.get_password(SERVICE, user)
        for old in LEGACY_SERVICES if secret is None else ():   # saved under an old name
            secret = self.backend.get_password(old, user)
            if secret is not None:   # move it across once
                try:
                    self.backend.set_password(SERVICE, user, secret)
                except Exception:
                    pass
                break
        return secret

    def cooldown(self, provider: str, label: str, seconds: float, reason: str) -> None:
        with self._lock, self._db:
            self._db.execute(
                "UPDATE keys SET cooldown_until=?, last_error=? WHERE provider=? AND label=?",
                (time.time() + seconds, reason[:200], provider, label),
            )

    def disable(self, provider: str, label: str, reason: str) -> None:
        with self._lock, self._db:
            self._db.execute(
                "UPDATE keys SET disabled=1, last_error=? WHERE provider=? AND label=?",
                (reason[:200], provider, label),
            )

    def mark_ok(self, provider: str, label: str) -> None:
        with self._lock, self._db:
            self._db.execute(
                "UPDATE keys SET last_error='', cooldown_until=0 WHERE provider=? AND label=?",
                (provider, label),
            )
