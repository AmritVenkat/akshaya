"""Connector hub: one place the daemon and the agent use to read GitHub, LeetCode and Google.

  * results are cached (default 10 minutes) to save API calls
  * every fetch is logged as tool_call / tool_result events
  * a broken connector never breaks the others: its section carries an error instead
"""

from __future__ import annotations

import asyncio
import time
from typing import Awaitable, Callable

from amrit import config
from amrit.connectors import github as gh
from amrit.connectors import google as gg
from amrit.connectors import health as hl
from amrit.connectors import leetcode as lc
from amrit.events import EventLog
from amrit.keys import KeyStore

Emit = Callable[..., Awaitable[None]]


class ConnectorError(RuntimeError):
    pass


class MailList(list):
    """Merged mail; `errors` names the accounts that could not be read."""

    def __init__(self, mails=(), errors=()):
        super().__init__(mails)
        self.errors = list(errors)


MAIL_CAP = 40   # most mails returned once several accounts are merged


class Hub:
    def __init__(self, cfg: config.Config, keys: KeyStore, log: EventLog):
        self.cfg = cfg
        self.keys = keys
        self.log = log
        self._cache: dict[str, tuple[float, object]] = {}
        self.ttl = cfg.cache_minutes * 60

    async def _run(self, key: str, label: str, fn, *args, emit: Emit | None = None,
                   force: bool = False):
        hit = self._cache.get(key)
        if hit and not force and time.time() - hit[0] < self.ttl:
            return hit[1]
        emit = emit or self._log_emit
        await emit("tool_call", label, tool=label.split()[0])
        started = time.perf_counter()
        try:
            res = await asyncio.to_thread(fn, *args)
        except Exception as e:
            msg = _friendly(e)
            await emit("tool_result", f"{label.split()[0]} failed: {msg}", ok=False,
                       tool=label.split()[0])
            raise ConnectorError(msg) from e
        await emit("tool_result", f"{label.split()[0]} ok ({time.perf_counter() - started:.1f}s)",
                   tool=label.split()[0])
        self._cache[key] = (time.time(), res)
        return res

    async def _log_emit(self, type: str, summary: str, **kw) -> None:
        self.log.emit(type, summary, trigger="system", **kw)

    # ---- connectors ----------------------------------------------------

    def _github_token(self) -> str:
        for k in self.keys.list("github"):
            if k.available:
                s = self.keys.secret("github", k.label)
                if s:
                    return s
        raise ConnectorError("No GitHub token. Add one: amrit keys add github")

    async def github(self, emit: Emit | None = None, force: bool = False) -> dict:
        def fetch():
            client = gh.GitHub(self._github_token())
            try:
                return client.summary()
            finally:
                client.close()

        return await self._run("github", "github.summary", fetch, emit=emit, force=force)

    async def leetcode(self, emit: Emit | None = None, force: bool = False) -> tuple[dict, dict | None]:
        user = self.cfg.leetcode_username

        def fetch():
            p = lc.profile(user)
            try:
                pick = lc.suggest(p)
            except lc.LeetCodeError:
                pick = None
            return p, pick

        return await self._run("leetcode", f"leetcode.profile {user}", fetch, emit=emit,
                               force=force)

    def _mail_accounts(self) -> list[str]:
        extras = [r["label"] for r in gg.extra_accounts()]
        if not extras:   # only the main one: a missing sign-in is reported by the search itself
            return [gg.MAIN]
        return ([gg.MAIN] if gg.is_connected() else []) + extras

    async def mail(self, query: str | None = None, n: int = 10, emit: Emit | None = None,
                   force: bool = False, account: str | None = None) -> MailList:
        """Search every connected Gmail account (or one), newest first. `n` is per account.
        One account failing does not fail the others; ConnectorError only if all do."""
        q = query or self.cfg.mail_query
        labels = [account] if account else self._mail_accounts()

        def one(label: str):
            extra = label != gg.MAIN
            args = (q, n, label) if extra else (q, n)
            name = f'gmail.search "{q}"' + (f" [{label}]" if extra else "")
            return self._run(f"mail:{q}:{n}:{label}", name, gg.gmail_search, *args,
                             emit=emit, force=force)

        results = await asyncio.gather(*(one(x) for x in labels), return_exceptions=True)
        mails: list[dict] = []
        errors: list[str] = []
        for label, res in zip(labels, results):
            if isinstance(res, ConnectorError):
                errors.append(f"gmail account '{label}' unavailable: {res}" if len(labels) > 1
                              else str(res))
            elif isinstance(res, BaseException):
                raise res
            else:
                mails.extend({**m, "account": label} for m in res)
        if len(errors) == len(labels):
            raise ConnectorError("; ".join(errors))
        if len(labels) > 1:
            mails = sorted(mails, key=lambda m: -m.get("t", 0))[:min(MAIL_CAP, n * len(labels))]
        return MailList(mails, errors)

    async def calendar(self, days: int = 7, emit: Emit | None = None,
                       force: bool = False) -> list[dict]:
        return await self._run(f"cal:{days}", f"calendar.upcoming {days}d",
                               gg.calendar_upcoming, days, emit=emit, force=force)

    async def calendar_day(self, emit: Emit | None = None) -> list[dict]:
        """Today from midnight plus the next 24 h, for the phone's side display."""
        return await self._run("cal:day", "calendar.today", gg.calendar_day, emit=emit)

    async def tasks(self, emit: Emit | None = None, force: bool = False) -> list[dict]:
        return await self._run("tasks", "tasks.list", gg.tasks_list, emit=emit, force=force)

    async def health(self, days: int = 7, emit: Emit | None = None, force: bool = False,
                     privacy: bool = False) -> dict:
        """Steps, sleep and resting heart rate from the Google Health API."""
        if privacy:   # local-only mode: no call leaves the laptop
            raise ConnectorError("Fitness is off in local-only mode.")
        return await self._run(f"health:{days}", f"health.summary {days}d", hl.summary, days,
                               emit=emit, force=force)

    async def brief(self, emit: Emit | None = None, force: bool = False) -> dict:
        """Today's tasks, events, streak, important mail and repo health, fetched together."""
        async def safe(coro):
            try:
                return {"ok": True, "data": await coro}
            except ConnectorError as e:
                return {"ok": False, "error": str(e)}

        cal, tasks, mail, leet, git = await asyncio.gather(
            safe(self.calendar(1, emit, force)),
            safe(self.tasks(emit, force)),
            safe(self.mail(self.cfg.mail_query, 8, emit, force)),
            safe(self.leetcode(emit, force)),
            safe(self.github(emit, force)),
        )
        return {"calendar": cal, "tasks": tasks, "mail": mail, "leetcode": leet, "github": git}

    def invalidate(self, prefix: str = "") -> None:
        for k in list(self._cache):
            if k.startswith(prefix):
                del self._cache[k]


def _friendly(e: Exception) -> str:
    if isinstance(e, (gg.NeedsLogin, gh.GitHubError, lc.LeetCodeError, ConnectorError, hl.HealthError)):
        return str(e)
    name = type(e).__name__
    if name == "HttpError":
        status = getattr(getattr(e, "resp", None), "status", "?")
        if status == 403:
            return ("Google API refused (403). Enable Gmail, Calendar and Tasks APIs in your "
                    "Google Cloud project.")
        return f"Google API error {status}"
    return f"{name}: {str(e)[:160]}"


def brief_text(b: dict) -> str:
    """Plain text version used in prompts."""
    out = []
    if b["calendar"]["ok"]:
        out.append("Today's calendar:\n" + gg.calendar_text(b["calendar"]["data"]))
    if b["tasks"]["ok"]:
        out.append("Open tasks:\n" + gg.tasks_text(b["tasks"]["data"]))
    if b["mail"]["ok"]:
        out.append("Recent important unread mail:\n" + gg.mail_text(b["mail"]["data"]))
    if b["leetcode"]["ok"]:
        out.append(lc.summary_text(*b["leetcode"]["data"]))
    if b["github"]["ok"]:
        out.append(gh.summary_text(b["github"]["data"]))
    missing = [k for k, v in b.items() if not v["ok"]]
    if missing:
        out.append("Unavailable: " + "; ".join(f"{k} ({b[k]['error']})" for k in missing))
    return "\n\n".join(out)
