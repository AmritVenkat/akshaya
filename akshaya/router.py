"""Task-based model router with a key pool.

  task -> ordered list of routes (e.g. chat: groq -> ollama)
  route -> provider client + the provider's keys, least-used first
  429  -> key cools down, try next key
  401  -> key disabled, try next key
  provider over its daily token budget -> skip to next route
  privacy mode -> local only

Fallback only happens before the first word is streamed; a mid-answer failure is
reported, never silently mixed with another model's answer.
"""

from __future__ import annotations

import json
from typing import AsyncIterator, Awaitable, Callable

from akshaya import config
from akshaya.events import EventLog
from akshaya.keys import KeyStore
from akshaya.llm import CallStats, ModelError, OllamaChat
from akshaya.providers import AuthFailed, GeminiChat, GroqChat, ProviderError, RateLimited

Emit = Callable[..., Awaitable[None]]

# route name -> provider whose keys it uses
ROUTE_PROVIDER = {"groq": "groq", "groq-fast": "groq", "gemini": "gemini", "ollama": "ollama"}


class Settings:
    """Tiny persistent key/value store for runtime toggles (privacy mode)."""

    def __init__(self, log: EventLog):
        self._db = log._db
        self._lock = log._lock
        with self._lock, self._db:
            self._db.execute("CREATE TABLE IF NOT EXISTS settings (k TEXT PRIMARY KEY, v TEXT)")

    def get(self, k: str, default=None):
        with self._lock:
            row = self._db.execute("SELECT v FROM settings WHERE k=?", (k,)).fetchone()
        return json.loads(row[0]) if row else default

    def set(self, k: str, v) -> None:
        with self._lock, self._db:
            self._db.execute("INSERT INTO settings (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE"
                             " SET v=excluded.v", (k, json.dumps(v)))


class Router:
    def __init__(self, cfg: config.Config, log: EventLog, keys: KeyStore,
                 clients: dict | None = None):
        self.cfg = cfg
        self.log = log
        self.keys = keys
        self.settings = Settings(log)
        self.clients = clients or {
            "ollama": OllamaChat(cfg.ollama_url, cfg.local_model),
            "groq": GroqChat(cfg.groq_model),
            "groq-fast": GroqChat(cfg.groq_fast_model),
            "gemini": GeminiChat(cfg.gemini_model),
        }
        self.last_stats = CallStats("none", "none")
        self.last_key_label = ""
        self.last_route = ""

    # ---- policy --------------------------------------------------------

    @property
    def privacy(self) -> bool:
        return bool(self.cfg.privacy or self.settings.get("privacy", False))

    def set_privacy(self, on: bool) -> None:
        self.settings.set("privacy", bool(on))

    def plan(self, task: str, messages: list[dict]) -> tuple[str, list[str]]:
        if self.privacy or task == "private":
            return "private", ["ollama"]
        size = sum(len(m.get("content", "")) for m in messages)
        if task in ("chat", "quick") and size > self.cfg.long_context_chars:
            task = "long"
        routes = self.cfg.routes.get(task) or self.cfg.routes.get("chat") or ["ollama"]
        routes = [r for r in routes if r in self.clients]
        if "ollama" not in routes:
            routes.append("ollama")  # local is always the last resort
        return task, routes

    def _budget(self, provider: str) -> int:
        return int(self.cfg.budgets.get(provider, 0))

    # ---- streaming -----------------------------------------------------

    async def stream(self, task: str, messages: list[dict], emit: Emit,
                     info: dict | None = None) -> AsyncIterator[str]:
        """Yield the answer. `info`, if given, gets this call's own stats/key/route: read
        those, not last_*, which another concurrent request may have overwritten."""
        task, routes = self.plan(task, messages)
        await emit("plan", f"task={task}  route: {' → '.join(routes)}"
                   + ("  (privacy mode)" if self.privacy else ""), task=task, routes=routes)
        usage = self.log.tokens_today()
        failures: list[str] = []

        for route in routes:
            provider = ROUTE_PROVIDER.get(route, route)
            client = self.clients[route]

            if provider == "ollama":
                try:
                    async for piece in client.stream(messages):
                        yield piece
                except ModelError as e:
                    failures.append(str(e))
                    break
                self._done(route, client.last_stats, "local", info)
                return

            budget = self._budget(provider)
            used = sum(v for (p, _), v in usage.items() if p == provider)
            if budget and used >= budget:
                await emit("system", f"{provider} daily budget reached ({used:,}/{budget:,} tokens)"
                           ", skipping", provider=provider)
                continue

            pool = [k for k in self.keys.list(provider) if k.available]
            if not pool:
                continue
            pool.sort(key=lambda k: usage.get((provider, k.label), 0))  # least used first

            for key in pool:
                secret = self.keys.secret(provider, key.label)
                if not secret:
                    self.keys.disable(provider, key.label, "secret missing from keyring")
                    continue
                started = False
                try:
                    async for piece in client.stream(messages, secret):
                        started = True
                        yield piece
                except RateLimited as e:
                    if started:
                        raise ModelError(f"{route} stopped mid-answer: rate limited") from e
                    wait = e.retry_after or 60
                    self.keys.cooldown(provider, key.label, wait, "rate limited")
                    await emit("system", f"{provider} key '{key.label}' rate-limited "
                               f"(cool down {wait:.0f}s), rotating", ok=False,
                               provider=provider, key_label=key.label)
                    continue
                except AuthFailed as e:
                    if started:
                        raise ModelError(str(e)) from e
                    self.keys.disable(provider, key.label, f"auth failed ({e.status})")
                    await emit("error", f"{provider} key '{key.label}' rejected ({e.status}); "
                               f"disabled. Fix: akshaya keys add {provider} --label {key.label}",
                               ok=False, provider=provider, key_label=key.label)
                    continue
                except ProviderError as e:
                    if started:
                        raise ModelError(str(e)) from e
                    failures.append(str(e))
                    await emit("error", f"{route} failed: {str(e)[:160]}; trying next route",
                               ok=False, provider=provider, key_label=key.label)
                    break  # provider-side problem: next route, not next key
                self.keys.mark_ok(provider, key.label)
                self._done(route, client.last_stats, key.label, info)
                return

        raise ModelError("No model available. " + (failures[-1] if failures else
                         "Add a key (akshaya keys add groq) or start Ollama."))

    def _done(self, route: str, stats: CallStats, key_label: str, info: dict | None) -> None:
        # no await between the client finishing and here, so its last_stats is this call's
        if info is not None:
            info.update(stats=stats, key=key_label, route=route)
        self.last_route = route
        self.last_stats = stats
        self.last_key_label = key_label
