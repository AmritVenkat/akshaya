"""The always-running core. CLI, robot and voice all talk to it, so they share
one memory, one log and one approval queue.

Transport: TCP on 127.0.0.1 only, newline-delimited JSON. Every request must carry
the random token the daemon writes to ~/.amrit/daemon.json at start, so other
programs and websites can't drive Amrit.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import math
import os
import secrets
import time
from pathlib import Path

from amrit import __version__, chat_actions, config
from amrit.agent import Agent
from amrit.events import EventLog
from amrit.files import FileIndex
from amrit import actions, agent_bridge, jobs, phone, recipes, skills
from amrit.approvals import Approvals
from amrit.deck import Deck
from amrit.hub import ConnectorError, Hub, brief_text
from amrit.humanize import humanize
from amrit.naming import bot_name
from amrit.scout import Scout
from amrit.keys import KeyStore
from amrit.llm import ModelError
from amrit.memory import KINDS, Memory
from amrit.projects import find_repos, project_detail, scan_repo
from amrit.redact import redact
from amrit.remote import RemoteLink
from amrit.vault import Vault
from amrit.voice_service import VoiceService, key_label
from amrit.router import Router
from amrit.untrusted import esc

MAX_LINE = 16 * 1024 * 1024
HEARTBEAT_S = 15
JOB_TICK_S = 30
JOB_TIMEOUT_S = 900    # a stuck model must not block every later job


class Daemon:
    def __init__(self, cfg: config.Config, clients: dict | None = None,
                 keys: KeyStore | None = None, telegram_http=None):
        self.cfg = cfg
        self.telegram = None            # phone chat, set up in start()
        self._telegram_http = telegram_http
        from amrit.redact import add_secret

        add_secret(cfg.ntfy_topic)
        self.log = EventLog(config.db_path(), config.logs_dir())
        self.keys = keys or KeyStore(config.db_path())
        self.router = Router(cfg, self.log, self.keys, clients)
        self.memory = Memory(self.log._db, self.log._lock)
        self.files = FileIndex(self.log._db, self.log._lock, cfg.file_roots, cfg.ollama_url,
                               cfg.embed_model)
        self.files.enabled = self.router.local_on
        self.hub = Hub(cfg, self.keys, self.log)
        self.approvals = Approvals(self.log._db, self.log._lock)
        self.vault = Vault(auto_lock_minutes=cfg.vault_auto_lock)
        self.scout = Scout(cfg, self.router, self.keys, self.approvals, self.memory, self.hub,
                           self.log)
        self.agent = Agent(self.log, self.router, self.memory, self.files,
                           cfg.allow_cloud_snippets, self.hub, self.approvals, cfg.web_search,
                           cfg.memory_learn)
        self._scout_lock = asyncio.Lock()
        from amrit.morning import Morning

        self.morning = Morning(cfg, self.router, self.hub, self.approvals)
        self.agent.morning = self.morning
        self.agent.about = self.about_state
        self.agent.act = self.chat_action
        self.agent.claude_status = lambda: self.claude.summary()
        self._morning_lock = asyncio.Lock()
        self.timer: dict | None = None
        self._timer_task: asyncio.Task | None = None
        with self.log._lock, self.log._db:
            self.log._db.execute(
                "CREATE TABLE IF NOT EXISTS sessions (id INTEGER PRIMARY KEY AUTOINCREMENT,"
                " label TEXT, minutes REAL, focus INTEGER, started REAL, ended REAL,"
                " completed INTEGER)")
        self._index_lock = asyncio.Lock()
        self._job_lock = asyncio.Lock()      # jobs run one at a time
        self._jobs_busy: set[int] = set()    # running or waiting to run
        self.token = secrets.token_urlsafe(32)
        self.started = time.time()
        self._server: asyncio.base_events.Server | None = None
        self._stop = asyncio.Event()
        self._tasks: set[asyncio.Task] = set()
        self._agent_gate = agent_bridge.PushGate()
        self.claude = agent_bridge.SessionTracker()      # what each Claude Code session does
        self.remote = RemoteLink(self, _owner_only)     # the phone app's link
        self.deck = Deck(self)                           # the phone's control deck
        self.voice = VoiceService(                       # push-to-talk for the desktop robot
            cfg, self._m_chat, lambda: self.router.privacy,
            lambda why: self.log.emit("error", why, ok=False, trigger="voice"))

    async def start(self) -> int:
        self._server = await asyncio.start_server(
            self._handle, "127.0.0.1", self.cfg.port, limit=MAX_LINE
        )
        port = self._server.sockets[0].getsockname()[1]
        state = {"pid": os.getpid(), "port": port, "token": self.token, "started": self.started}
        tmp = config.state_path().with_suffix(".tmp")
        tmp.write_text(json.dumps(state), encoding="utf-8")
        os.replace(tmp, config.state_path())
        _owner_only(config.state_path())
        removed = self.log.prune(self.cfg.retention_days)
        self.log.emit("system", f"daemon started on 127.0.0.1:{port} (v{__version__})",
                      pid=os.getpid(), pruned_events=removed)
        self._spawn(self._daily_prune())
        if self.cfg.reindex_hours > 0:
            self._spawn(self._reindex_loop())
        self._spawn(self._scheduler())
        if self.cfg.jobs_enabled:
            self._spawn(self._jobs_loop())
        self._spawn(self._vault_watch())
        self._spawn(self.voice.unload_loop())
        if os.name == "nt" and self.cfg.keep_awake_plugged:
            self._spawn(self._keep_awake())
        if self.cfg.ntfy_topic and self.cfg.phone_approvals:
            self._spawn(self._phone_loop())
        if self.setup_telegram():
            self._spawn(self._telegram_loop())
        if self.cfg.remote_enabled:
            self._spawn(self.remote.run())
        return port

    async def serve_forever(self) -> None:
        await self.start()
        await self._stop.wait()
        await self.close()

    async def close(self) -> None:
        if self._server:
            self._server.close()
            try:
                await asyncio.wait_for(self._server.wait_closed(), 2)
            except asyncio.TimeoutError:
                pass
        for t in list(self._tasks):
            t.cancel()
        self.voice.close()
        await self.remote.close()
        if self.telegram:
            await self.telegram.bot.close()
        self.log.emit("system", "daemon stopped")
        try:
            st = json.loads(config.state_path().read_text(encoding="utf-8"))
            if st.get("pid") == os.getpid():
                config.state_path().unlink()
        except (OSError, ValueError):
            pass
        self.log.close()
        self.keys.close()

    def stop(self) -> None:
        self._stop.set()

    def _spawn(self, coro) -> None:
        t = asyncio.create_task(coro)
        self._tasks.add(t)
        t.add_done_callback(self._task_done)

    def _task_done(self, t: asyncio.Task) -> None:
        self._tasks.discard(t)
        if not t.cancelled() and t.exception() is not None:
            e = t.exception()
            self.log.emit("error", f"background task {t.get_coro().__name__} stopped: "
                          f"{type(e).__name__}: {str(e)[:160]}", ok=False)

    # ---- schedule: scout, morning brief, evening check-in -----------------

    def _due(self, job: str, hour: int) -> bool:
        from datetime import datetime

        now = datetime.now()
        today = now.strftime("%Y-%m-%d")
        if hour < 0 or now.hour < hour or self.router.settings.get(f"last_{job}") == today:
            return False
        self.router.settings.set(f"last_{job}", today)
        return True

    async def _scheduler(self) -> None:
        await asyncio.sleep(30)
        while True:
            try:
                self.approvals.expire_old(14)
                await self._google_signin_reminders()
                await self._skills_nudge()
                from datetime import date
                gone = self.approvals.expire_past_deadline(date.today().isoformat())
                if gone:
                    self.log.emit("system", f"inbox: cleared {len(gone)} card"
                                  f"{'s' * (len(gone) != 1)} past their deadline: "
                                  + ", ".join(gone[:5]) + (" ..." if len(gone) > 5 else ""),
                                  trigger="schedule")
                # the Morning Drop replaces the old brief push; _due also catches up when the
                # laptop was off or asleep at that hour (it fires on the first check after it)
                if self._due("morning", self.cfg.morning_hour):
                    await self.run_morning("schedule")
                if self._due("scout", self.cfg.scout_hour):
                    await self.run_scout("schedule")
                if self._due("checkin", self.cfg.checkin_hour):
                    await self._push_checkin()
            except Exception as e:
                self.log.emit("error", f"scheduler: {type(e).__name__}: {e}", ok=False,
                              trigger="schedule")
            await asyncio.sleep(300)

    SIGNIN_REMIND_DAYS = 6   # Google signs Testing-mode apps out after 7 days

    async def _google_signin_reminders(self, now: float | None = None) -> list[str]:
        """Once a day per extra Gmail account: remind to sign in again from day 6, or at once
        if Google already signed it out. Returns the labels reminded (for tests)."""
        from datetime import date
        from amrit.connectors import google as gg

        now = now or time.time()
        today = date.fromtimestamp(now).isoformat()
        reminded = []
        for r in gg.extra_accounts():
            key = f"gsignin_reminded_{r['label']}"
            if self.router.settings.get(key) == today:
                continue
            age_days = (now - r["since"]) / 86400 if r.get("since") else 0
            expired = False
            if not self.router.privacy and (age_days >= self.SIGNIN_REMIND_DAYS - 1):
                try:   # a real check, from day 5 only, at most once a day
                    await asyncio.to_thread(gg.credentials, r["label"])
                except gg.NeedsLogin:
                    expired = True
                except Exception:
                    pass
            if not expired and age_days < self.SIGNIN_REMIND_DAYS:
                continue
            self.router.settings.set(key, today)
            who = r["email"] or r["label"]
            head = ("Google signed out" if expired else "Google signs out soon")
            msg = (f"🔑 {head}: {who} (Gmail '{r['label']}'). Sign in again so the hackathon "
                   f"scout keeps reading it:\namrit google login --account {r['label']}")
            self.log.emit("system", redact(msg.splitlines()[0]), trigger="schedule")
            sent = False
            if self.telegram and self.telegram.chat_id and not self.router.privacy:
                try:
                    await self.telegram.say(msg)
                    sent = True
                except Exception:
                    pass
            if not sent:
                await self._notify(msg, "🔑 Gmail sign-in", trigger="schedule", force=True)
            reminded.append(r["label"])
        return reminded

    async def _skills_nudge(self, now=None) -> bool:
        """One push a day when a learning streak ends tonight. True when it went out."""
        from datetime import datetime

        now = now or datetime.now()
        hour = self.cfg.skills_nudge_hour
        # held, not marked: it can still go out later tonight
        if (not self.cfg.skills_nudges or hour < 0 or now.hour < hour or self.router.privacy
                or self.focus_on):
            return False
        found = skills.evening_nudge(now.date())
        if not found:
            return False
        message, ids = found
        sent = False
        if self.telegram and self.telegram.chat_id is not None:
            try:
                await self.telegram.say(message)
                self.log.emit("notify", "phone chat: learning streak", trigger="schedule",
                              channel="telegram")
                sent = True
            except Exception as e:
                self.log.emit("notify", f"learning nudge not sent: {type(e).__name__}", ok=False,
                              trigger="schedule")
        if not sent:
            if not self.cfg.ntfy_topic:
                return False
            sent = await self._notify(message, "🔥 Learning streak", "schedule")
        if sent:
            skills.mark_nudged(ids, now.date())
        return sent

    def _ntfy_ok(self) -> bool:
        """ntfy is set up and allowed right now (local-only mode keeps every call local)."""
        return bool(self.cfg.ntfy_topic) and not self.router.privacy

    async def _notify(self, message: str, title: str | None = None, trigger: str = "schedule",
                      force: bool = False, tags: str = "robot") -> bool:
        """False only when a push was tried and failed."""
        if not self.cfg.ntfy_topic:
            return True
        if self.router.privacy:   # local-only: nothing leaves the PC
            self.log.emit("notify", "phone push held: local-only mode", trigger=trigger)
            return True
        title = title or bot_name()
        if self.focus_on and not force:
            self.log.emit("notify", f'muted during focus: "{title}"', trigger=trigger)
            return True
        from amrit.notify import send_ntfy

        try:
            await asyncio.to_thread(send_ntfy, self.cfg.ntfy_server, self.cfg.ntfy_topic,
                                    message[:3500], title=title, tags=tags)
            self.log.emit("notify", f'phone push: "{title}"', trigger=trigger, channel="ntfy")
            return True
        except Exception as e:
            status = getattr(getattr(e, "response", None), "status_code", None)
            self.log.emit("notify", f"phone push failed: {status or type(e).__name__}",
                          ok=False, trigger=trigger)
            return False

    async def _push_brief(self) -> None:
        b = await self.hub.brief(force=True)
        pending = self.approvals.pending_count()
        text = brief_text(b) + (f"\n\n📋 {pending} cards waiting: amrit inbox" if pending else "")
        await self._notify(text, "☀️ Your morning brief")

    async def _cloud_sent_today(self) -> bool:
        """Did the cloud watcher already send today's hackathons + news? Reads today's
        messages on your ntfy topic (ntfy keeps them 12 hours)."""
        if not self.cfg.ntfy_topic:
            return False
        import httpx
        from datetime import datetime

        since = int(datetime.now().replace(hour=0, minute=0, second=0).timestamp())
        try:
            r = await asyncio.to_thread(
                httpx.get, f"{self.cfg.ntfy_server.rstrip('/')}/{self.cfg.ntfy_topic}/json",
                params={"poll": "1", "since": str(since), "tags": "morning-cloud"}, timeout=10)
            return r.status_code == 200 and '"event":"message"' in r.text.replace(" ", "")
        except Exception:   # never log the URL: it holds the topic
            return False

    async def run_morning(self, trigger: str, push: bool = True, emit=None) -> dict:
        from datetime import datetime

        async with self._morning_lock:
            run = self.log.new_run(trigger if trigger in ("you", "robot", "voice") else "schedule",
                                   "morning drop")

            async def _emit(type: str, summary: str, **kw) -> None:
                self.log.emit(type, summary, run_id=run, trigger=trigger, **kw)
                if emit:
                    await emit(type, summary, **kw)

            sections, note = ("hackathons", "news", "insights", "today"), ""
            late = trigger == "schedule" and datetime.now().hour >= self.cfg.morning_hour + 2
            if trigger == "schedule" and await self._cloud_sent_today():
                sections = ("insights", "today")
                note = "Hackathons and news came earlier from the cloud. Here's your part:"
            await _emit("plan", "morning drop: " + ", ".join(sections))
            d = await self.morning.build(_emit, sections, late, note)
            if push:
                await self._notify(d["text"], "☀️ Morning drop", trigger, tags="morning")
                cards = (d.get("hackathons") or {}).get("cards") or []
                if cards and self._ntfy_ok() and self.cfg.phone_approvals:
                    for cid in cards:
                        try:
                            await asyncio.to_thread(phone.push_card, self.cfg.ntfy_server,
                                                    self.cfg.ntfy_topic, self.approvals.get(cid))
                        except Exception:
                            pass
            return d

    async def _push_checkin(self) -> None:
        lines = []
        try:
            p, _ = await self.hub.leetcode(force=True)
            if not p["submitted_today"]:
                lines.append(f"🧩 No LeetCode today yet: your {p['streak']}-day streak is at risk.")
        except ConnectorError:
            pass
        try:
            from datetime import date

            due = [t for t in await self.hub.tasks(force=True)
                   if t["due"] and t["due"][:10] <= date.today().isoformat()]
            if due:
                lines.append("✅ Due today: " + ", ".join(t["title"] for t in due[:5]))
        except ConnectorError:
            pass
        pending = self.approvals.pending_count()
        if pending:
            lines.append(f"📋 {pending} cards waiting for your yes/no.")
        if lines:
            await self._notify("\n".join(lines), "🌙 Evening check-in")

    async def run_scout(self, trigger: str, dry_run: bool = False, emit=None) -> dict:
        if self._scout_lock.locked():
            return {"busy": True}
        async with self._scout_lock:
            res = await self.scout.run(trigger, dry_run, emit)
        if res["cards"] and self._ntfy_ok():
            if self.cfg.phone_approvals:
                for cid in res["cards"]:
                    card = self.approvals.get(cid)
                    try:
                        await asyncio.to_thread(phone.push_card, self.cfg.ntfy_server,
                                                self.cfg.ntfy_topic, card)
                    except Exception:
                        pass
                self.log.emit("notify", f"phone: {len(res['cards'])} hackathon cards",
                              trigger=trigger, channel="ntfy")
            else:
                await self._notify(f"{len(res['cards'])} new hackathon cards: amrit inbox",
                                   "📋 Hackathon scout", trigger)
        return res

    async def decide(self, card_id: int, yes: bool, by: str, dry_run: bool = False) -> dict:
        card = self.approvals.get(card_id)
        if card is None or card["status"] != "pending":
            raise ValueError("no such card" if card is None else f"card #{card_id} is {card['status']}")
        if dry_run:
            return {"card": card, "plan": actions.plan(card), "dry_run": True}
        card = self.approvals.decide(card_id, yes, by)
        run = self.log.new_run(by if by in ("you", "robot", "voice", "app") else "system",
                               f"card #{card_id} {'yes' if yes else 'no'}")

        async def emit(type: str, summary: str, **kw) -> None:
            self.log.emit(type, summary, run_id=run, trigger="you", **kw)

        await emit("approval_answer", f'{"YES" if yes else "NO"} → "{card["title"]}" (via {by})',
                   card_id=card_id, answer=yes)
        if not yes:
            if card["kind"] == recipes.KIND:
                recipes.decline(card["payload"]["prompt"])
            return {"card": card, "status": "rejected"}
        try:
            status, result = await actions.execute(card, config.home(), emit,
                                                   self.scout.starter_idea)
        except Exception as e:  # never leave a card stuck in "approved"
            status, result = "failed", f"{type(e).__name__}: {str(e)[:200]}"
            await emit("error", f"card #{card_id} failed: {result}", ok=False)
        self.approvals.finish(card_id, status, result)
        self.hub.invalidate("tasks")
        self.hub.invalidate("cal")
        return {"card": self.approvals.get(card_id), "status": status, "result": result}

    async def chat_action(self, action: str, args: dict, by: str) -> dict:
        """One action on Amrit itself, asked for in chat (see chat_actions)."""
        return await chat_actions.execute(self, action, args, by)

    async def _phone_loop(self) -> None:
        since = self.router.settings.get("phone_since", "10m")
        while True:
            if self.router.privacy:   # local-only: don't poll ntfy either
                await asyncio.sleep(20)
                continue
            try:
                replies, new_since = await asyncio.to_thread(
                    phone.poll_replies, self.cfg.ntfy_server, self.cfg.ntfy_topic, since)
                for yes, cid, nonce in replies:
                    try:  # one bad reply must not drop the rest of the batch
                        card = self.approvals.get(cid)
                        if not card or card["status"] != "pending" or not hmac.compare_digest(
                                card["nonce"], nonce):
                            continue
                        await self.decide(cid, yes, "phone")
                    except Exception as e:
                        self.log.emit("error", f"phone answer for card #{cid} failed: "
                                      f"{type(e).__name__}: {str(e)[:120]}", ok=False)
                since = new_since
                self.router.settings.set("phone_since", since)
            except Exception as e:  # offline or ntfy hiccup: try again next round
                self.log.emit("system", f"phone poll: {type(e).__name__}", ok=False)
            await asyncio.sleep(20)

    # ---- phone chat (Telegram) ----------------------------------------

    def setup_telegram(self) -> bool:
        """Create the phone chat if it is enabled and a bot token is in the keyring."""
        if not self.cfg.telegram_enabled:
            return False
        try:
            token = next((s for k in self.keys.list("telegram") if not k.disabled
                          if (s := self.keys.secret("telegram", k.label))), None)
        except Exception as e:  # a locked keyring must not stop the daemon
            self.log.emit("error", f"phone chat: keyring: {type(e).__name__}", ok=False)
            return False
        if not token:
            return False
        from amrit.telegram import Bot, PhoneChat

        bot = Bot(token, self._telegram_http, blocked=lambda: self.router.privacy)
        self.telegram = PhoneChat(self, bot, _owner_only)
        loop = asyncio.get_running_loop()
        self.approvals.on_add = lambda cid: loop.call_soon_threadsafe(
            self._spawn, self.telegram.push_card(cid))
        return True

    async def _telegram_loop(self) -> None:
        delay = 0
        while True:
            if self.router.privacy:   # local-only: nothing leaves the laptop
                await asyncio.sleep(10)
                continue
            started = time.monotonic()
            try:
                got = await self.telegram.poll_once()
                delay = 0
                if not got and time.monotonic() - started < 1:
                    await asyncio.sleep(1)   # never spin if the long poll returns at once
            except Exception as e:  # offline or a Telegram hiccup
                delay = min(delay * 2 or 5, 300)
                self.log.emit("system", f"phone chat poll: {type(e).__name__}: {str(e)[:120]}",
                              ok=False)
                await asyncio.sleep(delay)

    async def _m_phone(self, params, send, reader) -> None:
        from amrit import telegram

        action = params.get("action", "status")
        if action == "pair":
            why = None
            if self.telegram is None:
                why = ("phone chat is off. Run: amrit keys add telegram main, check [telegram] "
                       "enabled = true, then amrit daemon restart")
            elif self.router.privacy:
                why = "local-only mode is on, so the bot is paused (amrit privacy off)"
            if why:
                await send({"type": "error", "message": why})
                return
            await send({"type": "phone", "code": self.telegram.new_code(), "minutes": 10})
            return
        if action == "unpair":
            if self.telegram:
                self.telegram.unpair()
            else:
                st = telegram.load_state()
                if st.pop("chat_id", None) is not None:
                    telegram.state_path().write_text(json.dumps(st), encoding="utf-8")
            self.log.emit("system", "phone chat unpaired", trigger="you")
        await send({"type": "phone", "paired": telegram.load_state().get("chat_id") is not None,
                    "running": self.telegram is not None, "privacy": self.router.privacy})

    # ---- phone app (remote.py); CLI only, never in REMOTE_ALLOWED or the panel ----

    async def _m_app_pair_code(self, params, send, reader) -> None:
        await self.remote.refresh()   # Tailscale may have come up since the last check
        try:
            code = self.remote.new_code()
        except ValueError as e:
            await send({"type": "error", "message": str(e)})
            return
        await send({"type": "app_code", **code})

    async def _m_app_devices(self, params, send, reader) -> None:
        await send({"type": "app_devices", "devices": self.remote.devices.public()})

    async def _m_app_revoke(self, params, send, reader) -> None:
        device_id = str(params.get("id", ""))[:12]
        if not self.remote.revoke(device_id):
            await send({"type": "error", "message": f"no device {device_id!r} (amrit phone devices)"})
            return
        await send({"type": "ok"})

    # ---- timers, focus, keep-awake ------------------------------------

    @property
    def focus_on(self) -> bool:
        return bool(self.timer and self.timer["focus"])

    def timer_state(self) -> dict | None:
        if not self.timer:
            return None
        return {**self.timer, "remaining_s": max(0, round(self.timer["ends"] - time.time()))}

    def start_timer(self, minutes: float, label: str, focus: bool, by: str = "you") -> dict:
        if not math.isfinite(minutes) or minutes <= 0 or minutes > 600:
            raise ValueError("minutes must be between 1 and 600")
        if self._timer_task:
            self._end_timer(completed=False)
        now = time.time()
        self.timer = {"label": label.strip()[:120] or "Focus", "minutes": minutes,
                      "focus": focus, "started": now, "ends": now + minutes * 60, "by": by}
        self._timer_task = asyncio.create_task(self._timer_run())
        self.log.emit("system", f"{'focus' if focus else 'timer'} started: {self.timer['label']} "
                      f"({minutes:g}m)", trigger=by if by in ("you", "robot", "voice", "phone", "app")
                      else "you")
        return self.timer_state()

    def _end_timer(self, completed: bool) -> None:
        t = self.timer
        if not t:
            return
        if self._timer_task and not self._timer_task.done() and not completed:
            self._timer_task.cancel()
        self._timer_task = None
        self.timer = None
        mins = round((time.time() - t["started"]) / 60, 2)
        with self.log._lock, self.log._db:
            self.log._db.execute(
                "INSERT INTO sessions (label, minutes, focus, started, ended, completed)"
                " VALUES (?,?,?,?,?,?)", (t["label"], mins, int(t["focus"]), t["started"],
                                           time.time(), int(completed)))
        self.log.emit("system", f"{'focus' if t['focus'] else 'timer'} "
                      f"{'done' if completed else 'stopped'}: {t['label']} ({mins:g}m)",
                      trigger="system", timer_done=completed, label=t["label"])

    async def _timer_run(self) -> None:
        try:
            await asyncio.sleep(max(0, self.timer["ends"] - time.time()))
        except asyncio.CancelledError:
            return
        label = self.timer["label"]
        self._end_timer(completed=True)
        await self._notify(f"⏰ Time's up: {label}", f"{bot_name()} timer", "system", force=True)

    def focus_today_minutes(self) -> float:
        from amrit.events import parse_since

        with self.log._lock:
            r = self.log._db.execute("SELECT COALESCE(SUM(minutes),0) FROM sessions"
                                     " WHERE focus=1 AND started >= ?",
                                     (parse_since("today"),)).fetchone()
        return float(r[0])

    async def _keep_awake(self) -> None:
        import ctypes

        class Power(ctypes.Structure):
            _fields_ = [("ACLineStatus", ctypes.c_byte), ("BatteryFlag", ctypes.c_byte),
                        ("BatteryLifePercent", ctypes.c_byte), ("Reserved1", ctypes.c_byte),
                        ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]

        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        k32 = ctypes.windll.kernel32
        awake = None
        while True:
            try:
                st = Power()
                plugged = (bool(k32.GetSystemPowerStatus(ctypes.byref(st)))
                           and st.ACLineStatus == 1)
                if plugged != awake:
                    # same thread every call: the event loop thread owns this state
                    k32.SetThreadExecutionState(ES_CONTINUOUS
                                                | (ES_SYSTEM_REQUIRED if plugged else 0))
                    awake = plugged
                    self.log.emit("system", "keep-awake " + ("on (plugged in)" if plugged
                                                              else "off (on battery)"))
            except Exception as e:
                self.log.emit("error", f"keep-awake: {type(e).__name__}", ok=False)
            await asyncio.sleep(120)

    def is_night(self) -> bool:
        from datetime import datetime

        h, s, e = datetime.now().hour, self.cfg.night_start, self.cfg.night_end
        return (h >= s or h < e) if s > e else (s <= h < e)

    async def _reindex_loop(self) -> None:
        await asyncio.sleep(60)  # let the laptop settle after login
        while True:
            try:
                await self.scan_projects("schedule")
                await self.index_files("schedule")
            except Exception as e:
                self.log.emit("error", f"scheduled re-index failed: {e}", ok=False,
                              trigger="schedule")
            await asyncio.sleep(self.cfg.reindex_hours * 3600)

    async def scan_projects(self, trigger: str = "you") -> list[dict]:
        run = self.log.new_run(trigger, "project scan")
        self.log.emit("tool_call", "projects.scan", run_id=run, trigger=trigger,
                      roots=self.cfg.file_roots)
        # Downloads holds unpacked archives from strangers: not a place for your projects.
        roots = [r for r in self.cfg.file_roots if Path(r).name.lower() != "downloads"]
        repos = await asyncio.to_thread(find_repos, roots, self.cfg.home_repos)
        out = []
        for r in repos:
            info = await asyncio.to_thread(scan_repo, r)
            self.memory.upsert_project(info)
            out.append(info)
        self.memory.remove_missing_projects({str(r) for r in repos})
        self.log.emit("tool_result", f"{len(out)} repos found", run_id=run, trigger=trigger,
                      repos=[o["name"] for o in out])
        return out

    async def index_files(self, trigger: str = "you", full: bool = False,
                          progress=None) -> dict:
        if self._index_lock.locked():
            return {"busy": True}
        async with self._index_lock:
            run = self.log.new_run(trigger, "file index")
            self.log.emit("tool_call", f"files.index{' --full' if full else ''}", run_id=run,
                          trigger=trigger)
            loop = asyncio.get_running_loop()

            def prog(msg: str) -> None:
                if progress:
                    asyncio.run_coroutine_threadsafe(progress(msg), loop)

            res = await asyncio.to_thread(self.files.index, full, prog)
            self.log.emit("tool_result", f"indexed {res['indexed']} files, {res['chunks']} chunks,"
                          f" removed {res['removed']} ({res['seconds']}s)"
                          + ("" if res["embeddings"] else ", keyword-only"),
                          run_id=run, trigger=trigger, **res)
            return res

    async def _daily_prune(self) -> None:
        while True:
            await asyncio.sleep(86400)
            try:
                self.log.prune(self.cfg.retention_days)
            except Exception as e:  # e.g. database is locked: try again tomorrow
                self.log.emit("error", f"log prune failed: {type(e).__name__}", ok=False)

    # ---- protocol ------------------------------------------------------

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        async def send(msg: dict) -> None:
            writer.write((json.dumps(msg, ensure_ascii=False, default=str) + "\n").encode("utf-8"))
            await writer.drain()

        try:
            try:
                line = await asyncio.wait_for(reader.readline(), 10)
            except asyncio.TimeoutError:
                return
            if not line:
                return
            try:
                req = json.loads(line)
            except ValueError:
                await send({"type": "error", "message": "bad request"})
                return
            if not hmac.compare_digest(str(req.get("token", "")), self.token):
                await send({"type": "error", "message": "unauthorized"})
                return
            method = req.get("method")
            params = req.get("params") or {}
            handler = getattr(self, f"_m_{method}", None)
            if handler is None:
                await send({"type": "error", "message": f"unknown method {method!r}"})
                return
            await handler(params, send, reader)
        except (ConnectionError, asyncio.IncompleteReadError):
            pass  # client went away
        except Exception as e:  # never let one bad request kill the daemon
            self.log.emit("error", f"daemon: {type(e).__name__}: {e}", ok=False)
            try:
                await send({"type": "error", "message": f"{type(e).__name__}: {e}"})
            except Exception:
                pass
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    async def _m_ping(self, params, send, reader) -> None:
        await send({"type": "pong", "version": __version__})

    def about_state(self) -> str:
        """Amrit's own live state, in plain lines, for chat questions about Amrit itself.
        Names and counts only: no secrets, no file contents."""
        from datetime import datetime

        lines = [f"Version {__version__}. Local model: {self.cfg.local_model}. Chat route: "
                 + " -> ".join(self.cfg.routes.get("chat", []) or ["default"]) + "."]
        lines.append("Local-only mode: " + ("ON (nothing leaves this laptop)" if self.router.privacy
                                            else "off"))
        t = self.timer_state()
        lines.append(f"Timer: {t['label']} with {t['remaining_s'] // 60} min left"
                     + (" (focus: pushes muted)" if t.get("focus") else "") if t else "Timer: none running")
        lines.append(f"Cards waiting for a yes/no: {self.approvals.pending_count()}")
        rs = recipes.list_all()
        lines.append(f"Saved recipes: {len(rs)}" + (": " + ", ".join(
            f"{r['name']} ({r['title']}, run {r.get('runs', 0)}x)" for r in rs[:12]) if rs else ""))
        js = jobs.list_all()
        if js:
            lines.append(f"Recurring jobs: {len(js)}")
            for j in js[:12]:
                nxt = (datetime.fromtimestamp(j["next_run"]).strftime("%a %d %b %H:%M")
                       if j.get("next_run") else "not scheduled")
                lines.append(f"  #{j['id']} {j['title']}: {jobs.describe(j['schedule'])}, "
                             + ("paused" if j.get("paused") else f"next {nxt}"))
        else:
            lines.append("Recurring jobs: none")
        paired = bool(self.telegram and self.telegram.chat_id)
        lines.append("Phone: Telegram chat " + ("paired" if paired else
                     "bot running, not paired (amrit phone pair)" if self.telegram else
                     "not set up (amrit keys add telegram main)")
                     + "; ntfy pushes " + ("on" if self.cfg.ntfy_topic else "off"))
        lines.append(self.remote.state_line())
        lines.append("Phone control deck: " + ("on" if self.cfg.remote_enabled else "off")
                     + "; screen view " + ("on" if self.deck.screen_allowed() else "off"))
        try:
            from amrit.connectors import google as gg, health as hl
            google, health = gg.is_connected(), hl.is_connected()
        except Exception:
            google = health = False
        keys = {p: sum(1 for k in self.keys.list(p) if k.available)
                for p in ("groq", "gemini", "tavily", "brave", "github")}
        try:
            mailboxes = gg.accounts()
        except Exception:
            mailboxes = []
        if mailboxes:
            lines.append("Gmail accounts: " + ", ".join(
                a["label"] + (f" ({a['email']})" if a["email"] else "") for a in mailboxes)
                + ". Extra accounts are mail-only and read-only.")
        lines.append("Accounts: Google (Gmail/Calendar/Tasks) " + ("connected" if google else "not connected")
                     + "; Google Health " + ("connected" if health else "not connected")
                     + "; GitHub " + ("connected" if keys["github"] else "no token")
                     + "; LeetCode " + (f"user {self.cfg.leetcode_username}"
                                        if self.cfg.leetcode_username else "not set"))
        lines.append(f"Model keys: groq {keys['groq']}, gemini {keys['gemini']}; web search keys: "
                     f"tavily {keys['tavily']}, brave {keys['brave']}")
        lines.append(skills.summary_line())
        lines.append(f"Morning Drop at {self.cfg.morning_hour}:00, evening check-in at "
                     f"{self.cfg.checkin_hour}:00")
        lines.append(f"Voice: hold {key_label(self.cfg.voice_hotkey)} to talk (Whisper "
                     f"{self.cfg.whisper_model} on this laptop; spoken answers "
                     f"{'on' if self.cfg.voice_speak else 'off'})"
                     if self.cfg.voice_enabled else "Voice: off ([voice] enabled = false)")
        claude = self.claude.view()
        lines.append("Claude Code: hooks " + ("connected" if claude["hooks"] else
                     "not connected (amrit hook install)")
                     + f"; {len(claude['sessions'])} sessions, {claude['today']['turns']} turns today")
        if claude["sessions"]:
            lines.append(self.claude.summary())
        v = self.vault.status()
        lines.append("Vault: " + ("not set up" if not v["set_up"] else
                                  "unlocked" if v["unlocked"] else "locked"))
        return "\n".join(lines)

    async def _m_status(self, params, send, reader) -> None:
        await send({
            "type": "status",
            "version": __version__,
            "pid": os.getpid(),
            "uptime_s": round(time.time() - self.started),
            "routes": {k: v for k, v in self.cfg.routes.items()},
            "privacy": self.router.privacy,
            "keys": {p: sum(1 for k in self.keys.list(p) if k.available)
                     for p in ("groq", "gemini", "tavily", "brave", "github")},
            "local_model": self.cfg.local_model,
            "pending_cards": self.approvals.pending_count(),
            "home": str(config.home()),
        })

    async def _m_chat(self, params, send, reader) -> None:
        messages = params.get("messages") or []
        if not messages or messages[-1].get("role") != "user":
            await send({"type": "error", "message": "chat needs messages ending with a user message"})
            return
        clean = [{"role": m["role"], "content": str(m.get("content", ""))}
                 for m in messages if m.get("role") in ("user", "assistant")]
        task = params.get("task", "chat")
        if task not in self.cfg.routes:
            task = "chat"
        turn = recipes.Turn()

        async def watched(msg: dict) -> None:
            turn.see(msg)
            if msg.get("type") == "done":   # before it goes out, so the caller sees the offer
                card = self.offer_recipe(clean[-1]["content"], turn)
                if card:
                    await send({"type": "event", "event": card})
            await send(msg)

        await self.agent.chat(clean, params.get("trigger", "you"), watched, task=task)

    # ---- voice: local protocol only, never in REMOTE_ALLOWED or the panel ----

    async def _m_voice_start(self, params, send, reader) -> None:
        await self.voice.start(send)

    async def _m_voice_stop(self, params, send, reader) -> None:
        await self.voice.stop(send)

    async def _m_voice_cancel(self, params, send, reader) -> None:
        await self.voice.cancel()
        await send({"type": "voice", "state": "idle"})

    async def _m_voice_config(self, params, send, reader) -> None:
        await send({"type": "voice_config", "enabled": self.cfg.voice_enabled,
                    "hotkey": self.cfg.voice_hotkey, "speak": self.cfg.voice_speak})

    # ---- recipes -------------------------------------------------------

    def offer_recipe(self, prompt: str, turn: recipes.Turn) -> dict | None:
        """After a multi-tool turn, make a "save this?" card. Returns its log event.
        Never for private or sensitive replies, and never breaks the chat."""
        done = turn.done
        if (not self.cfg.recipes_offer or not done or done.get("private") or done.get("sensitive")
                or done.get("action")
                or len(turn.tools) < max(1, self.cfg.recipes_min_tools)
                or len(redact(prompt).strip()) > recipes.MAX_PROMPT
                or len(prompt.split()) < 3):   # greetings like "good morning" aren't recipes
            return None
        try:
            waiting = any(c["kind"] == recipes.KIND for c in self.approvals.list("pending", 200)
                          if recipes.prompt_hash(c["payload"]["prompt"])
                          == recipes.prompt_hash(prompt))
            if waiting or not recipes.claim_offer(prompt):
                return None
            s = recipes.suggest(prompt, list(turn.tools))
            cid = self.approvals.add(recipes.KIND, f'Save recipe "{s["title"]}"', {
                **s, "why": "Save this as a recipe so you can run it again by name"})
            ev = self.log.emit("approval_requested",
                               f'"Save recipe {s["title"]}" → waiting for your yes/no',
                               run_id=done.get("run_id"), trigger="system", card_id=cid)
            # the phone chat hears about it through approvals.on_add; ntfy is pushed here
            if (self.cfg.ntfy_topic and self.cfg.phone_approvals and not self.router.privacy
                    and not self.focus_on):
                self._spawn(self._push_ntfy_card(cid))
            return ev
        except Exception as e:
            self.log.emit("error", f"recipe offer: {type(e).__name__}: {str(e)[:120]}", ok=False)
            return None

    async def _push_ntfy_card(self, card_id: int) -> None:
        if not self._ntfy_ok():
            return
        try:
            await asyncio.to_thread(phone.push_card, self.cfg.ntfy_server, self.cfg.ntfy_topic,
                                    self.approvals.get(card_id))
        except Exception as e:   # never log the URL: it holds the topic
            self.log.emit("notify", f"phone push failed: {type(e).__name__}", ok=False)

    async def run_recipe(self, name: str, send, trigger: str = "recipe") -> None:
        """Run a saved prompt as a fresh chat. Recipe runs are never offered again."""
        rec = recipes.get(name)
        if rec is None:
            await send({"type": "error", "message": f"no recipe named {str(name)[:40]!r} "
                                                    "(amrit recipe list)"})
            return
        recipes.record_run(rec["name"])
        await self._run_saved(rec["prompt"], f"recipe:{rec['name']}", f'recipe "{rec["title"]}"',
                              "recipe", trigger, send)

    async def _run_saved(self, prompt: str, conversation: str, label: str, source: str,
                         trigger: str, send) -> None:
        """One saved request as a fresh chat (recipes and jobs)."""
        run = self.log.new_run(source, conversation)
        ev = self.log.emit("user_input", label, run_id=run, trigger=source,
                           conversation=conversation)
        await send({"type": "event", "event": ev})
        await self.agent.chat([{"role": "user", "content": prompt}], trigger, send)

    async def _m_recipe_run(self, params, send, reader) -> None:
        await self.run_recipe(str(params.get("name", "")), send)

    async def _m_recipe_list(self, params, send, reader) -> None:
        await send({"type": "recipes", "recipes": recipes.list_all()})

    async def _m_recipe_add(self, params, send, reader) -> None:
        """Manual save: you typed the prompt yourself, so no card."""
        try:
            rec = recipes.save(str(params.get("prompt", "")), name=params.get("name"))
        except ValueError as e:
            await send({"type": "error", "message": str(e)})
            return
        self.log.emit("file_write", f"recipes: saved {rec['name']}", trigger="you")
        await send({"type": "recipe", "recipe": rec})

    async def _m_recipe_delete(self, params, send, reader) -> None:
        name = str(params.get("name", ""))
        if not recipes.delete(name):
            await send({"type": "error", "message": f"no recipe named {name[:40]!r}"})
            return
        self.log.emit("file_write", f"recipes: removed {name[:40]}", trigger="you")
        await send({"type": "ok"})

    # ---- recurring jobs ------------------------------------------------

    async def _jobs_loop(self) -> None:
        while True:
            await asyncio.sleep(JOB_TICK_S)
            try:
                await self.run_due_jobs()
            except Exception as e:
                self.log.emit("error", f"jobs: {type(e).__name__}: {str(e)[:160]}", ok=False,
                              trigger="job")

    async def run_due_jobs(self, now: float | None = None) -> None:
        for job_id in jobs.claim_due(self.cfg.jobs_catch_up_hours, now):
            await self.run_job(job_id)

    async def run_job(self, job_id: int, send=None) -> bool:
        """Run one job and deliver its answer. `send` also streams it to a caller."""
        if job_id in self._jobs_busy:
            if send:
                await send({"type": "error", "message": f"job #{job_id} is already running"})
            return False
        self._jobs_busy.add(job_id)
        try:
            async with self._job_lock:
                return await self._run_job(job_id, send)
        finally:
            self._jobs_busy.discard(job_id)

    async def _run_job(self, job_id: int, caller) -> bool:
        job = jobs.get(job_id)   # read again: it may be paused or gone since it was claimed
        if job is None or (job["paused"] and caller is None):
            return False
        result: dict = {}

        async def forward(msg: dict) -> None:
            nonlocal caller
            if caller is None:
                return
            try:
                await caller(msg)
            except (ConnectionError, RuntimeError):   # they left: the job still finishes
                caller = closed

        async def closed(msg: dict) -> None:
            return

        async def send(msg: dict) -> None:
            if msg.get("type") in ("done", "error"):
                result.update(msg)   # passed on after delivery
            else:
                await forward(msg)

        try:
            rec = recipes.get(job["recipe"]) if job.get("recipe") else None
            if job.get("recipe") and rec is None:
                result.update(type="error", message=f"no recipe named {job['recipe']!r}")
            else:
                if rec:
                    recipes.record_run(rec["name"])
                await asyncio.wait_for(self._run_saved(
                    rec["prompt"] if rec else job["prompt"], f"job:{job['id']}",
                    f'job "{job["title"]}"', "job", "job", send), JOB_TIMEOUT_S)
        except Exception as e:
            result.update(type="error", message=f"{type(e).__name__}: {str(e)[:160]}")
        ok = result.get("type") == "done"
        if not ok:
            result.setdefault("type", "error")
            result.setdefault("message", "no answer")
            self.log.emit("error", f"job #{job['id']} failed: {result['message']}"[:200],
                          ok=False, trigger="job")
        else:
            ok = await self._deliver_job(job, result)
        jobs.record(job["id"], ok)
        await forward(result)
        return ok

    async def _deliver_job(self, job: dict, done: dict) -> bool:
        """Send the answer to the phone. A private one never leaves the laptop."""
        from amrit.telegram import PRIVATE_NOTICE, plain

        title = f"⏰ {job['title']}"
        if self.router.privacy or self.focus_on:
            why = "local-only mode" if self.router.privacy else "focus mode"
            self.log.emit("notify", f'job #{job["id"]} not sent: {why}', trigger="job")
            return True
        private = bool(done.get("private") or done.get("sensitive"))
        text = PRIVATE_NOTICE if private else redact(plain(done.get("text") or "")) or "(empty answer)"
        if self.telegram and self.telegram.chat_id is not None:
            try:
                await self.telegram.say(f"{title}\n\n{text}")
            except Exception as e:
                self.log.emit("notify", f"job #{job['id']} not sent: {type(e).__name__}: "
                              f"{str(e)[:120]}", ok=False, trigger="job")
                return False
            self.log.emit("notify", f'phone chat: "{title}"', trigger="job", channel="telegram")
            return True
        return await self._notify(text if private else text[:300], title, "job")

    async def _m_job_list(self, params, send, reader) -> None:
        await send({"type": "jobs", "enabled": self.cfg.jobs_enabled,
                    "jobs": [{**j, "describe": jobs.describe(j["schedule"])}
                             for j in jobs.list_all()]})

    async def _m_job_add(self, params, send, reader) -> None:
        try:
            job = jobs.add(str(params.get("schedule", "")), params.get("recipe"),
                           params.get("prompt"), params.get("title"))
        except ValueError as e:
            await send({"type": "error", "message": str(e)})
            return
        self.log.emit("file_write", f"jobs: added #{job['id']}", trigger="you")
        await send({"type": "job", "job": {**job, "describe": jobs.describe(job["schedule"])}})

    async def _job_change(self, send, params, verb: str, change) -> None:
        job_id = str(params.get("id", ""))[:12]
        if not change(job_id):
            await send({"type": "error", "message": f"no job #{job_id} (amrit job list)"})
            return
        self.log.emit("file_write", f"jobs: {verb} #{job_id}", trigger="you")
        await send({"type": "ok"})

    async def _m_job_pause(self, params, send, reader) -> None:
        await self._job_change(send, params, "paused", lambda i: jobs.set_paused(i, True))

    async def _m_job_resume(self, params, send, reader) -> None:
        await self._job_change(send, params, "resumed", lambda i: jobs.set_paused(i, False))

    async def _m_job_delete(self, params, send, reader) -> None:
        await self._job_change(send, params, "removed", jobs.delete)

    async def _m_job_run(self, params, send, reader) -> None:
        job = jobs.get(str(params.get("id", "")))
        if job is None:
            await send({"type": "error", "message": f"no job #{str(params.get('id', ''))[:12]}"
                                                    " (amrit job list)"})
            return
        await self.run_job(job["id"], send)

    async def _m_access(self, params, send, reader) -> None:
        """What Amrit can reach right now, for the Access view. Labels only, never secrets."""
        from amrit.connectors import google as gg

        def keys(provider: str) -> list[dict]:
            return [{"label": k.label, "available": k.available} for k in self.keys.list(provider)]

        await send({"type": "access", "access": {
            "privacy": self.router.privacy,
            "privacy_forced": self.cfg.privacy,
            "models": {"groq": keys("groq"), "gemini": keys("gemini"),
                       "local": self.cfg.local_model, "local_on": self.router.local_on},
            "google": {"client_file": gg.client_file().exists(), "connected": gg.is_connected(),
                       "scopes": list(gg.SCOPES)},
            "github": keys("github"),
            "search": {"tavily": keys("tavily"), "brave": keys("brave")},
            "phone": {"ntfy": bool(self.cfg.ntfy_topic), "approvals": self.cfg.phone_approvals},
            "files": {"roots": list(self.cfg.file_roots),
                      "cloud_snippets": self.cfg.allow_cloud_snippets},
            "leetcode": self.cfg.leetcode_username,
        }})

    # ---- profile and vault (local files under ~/.amrit, never sent to a model) ----

    async def _m_profile_get(self, params, send, reader) -> None:
        from amrit import profile as prof

        projects = self.memory.projects()
        await send({"type": "profile", "profile": prof.load(),
                    "auto": {"stack": prof.auto_stack(projects),
                             "projects": prof.auto_projects(projects),
                             "leetcode": self.cfg.leetcode_username}})

    async def _m_profile_save(self, params, send, reader) -> None:
        from amrit import profile as prof

        p = prof.save(params.get("profile") or {})
        self.log.emit("system", "profile updated", trigger="you")
        await send({"type": "profile", "profile": p})

    async def _vault_watch(self) -> None:
        """Auto-lock the vault (and empty vault/.open) once it has sat unused."""
        while True:
            await asyncio.sleep(30)
            was = self.vault.status()["unlocked"]
            self.vault.tick()
            if was and not self.vault.status()["unlocked"]:
                self.log.emit("system", "vault: locked after inactivity", trigger="system")

    async def _vault_op(self, send, fn, *args) -> None:
        from amrit.vault import VaultError

        try:
            await send(await asyncio.to_thread(fn, *args))
        except (VaultError, OSError) as e:
            await send({"type": "error", "message": str(e)})

    async def _m_vault_list(self, params, send, reader) -> None:
        await self._vault_op(send, lambda: {"type": "vault", **self.vault.list()})

    async def _m_vault_add(self, params, send, reader) -> None:
        paths = [str(p) for p in (params.get("paths") or [])]

        def go():
            added = self.vault.add(paths, str(params.get("category") or "Other"))
            self.log.emit("file_write", f"vault: added {len(added)} file(s) to "
                          f"{added[0]['category'] if added else '-'}", trigger="you")
            return {"type": "vault_added", "added": added}

        await self._vault_op(send, go)

    async def _m_vault_update(self, params, send, reader) -> None:
        await self._vault_op(send, lambda: {"type": "vault_item", "item": self.vault.update(
            str(params.get("id", "")), params.get("changes") or {})})

    async def _m_vault_remove(self, params, send, reader) -> None:
        def go():
            it = self.vault.remove(str(params.get("id", "")))
            self.log.emit("file_write", "vault: moved a file to vault/.trash", trigger="you")
            return {"type": "vault_removed", "id": it["id"]}

        await self._vault_op(send, go)

    async def _m_vault_open(self, params, send, reader) -> None:
        """Decrypt one file into vault/.open for the window to hand to its default program."""
        await self._vault_op(send, lambda: {"type": "vault_path",
                                            "path": str(self.vault.open(str(params.get("id", ""))))})

    # the passcode arrives in params and is never logged, stored or echoed back
    async def _m_vault_status(self, params, send, reader) -> None:
        await self._vault_op(send, lambda: {"type": "vault_status", **self.vault.status()})

    async def _m_vault_setup(self, params, send, reader) -> None:
        def go():
            st = self.vault.setup(str(params.get("passcode", "")))
            self.log.emit("system", f"vault: passcode set, encrypted ({st['moved']} file(s) moved in)",
                          trigger="you")
            return {"type": "vault_status", **st}
        await self._vault_op(send, go)

    async def _m_vault_unlock(self, params, send, reader) -> None:
        def go():
            try:
                st = self.vault.unlock(str(params.get("passcode", "")))
            except Exception:
                self.log.emit("system", "vault: unlock refused", ok=False, trigger="you")
                raise
            self.log.emit("system", "vault: unlocked", trigger="you")
            return {"type": "vault_status", **st}
        await self._vault_op(send, go)

    async def _m_vault_lock(self, params, send, reader) -> None:
        def go():
            st = self.vault.lock()
            self.log.emit("system", "vault: locked", trigger="you")
            return {"type": "vault_status", **st}
        await self._vault_op(send, go)

    async def _m_vault_change(self, params, send, reader) -> None:
        def go():
            st = self.vault.change_passcode(str(params.get("old", "")), str(params.get("new", "")))
            self.log.emit("system", "vault: passcode changed", trigger="you")
            return {"type": "vault_status", **st}
        await self._vault_op(send, go)

    async def _m_google_logout(self, params, send, reader) -> None:
        """Forget the saved Google sign-in on this laptop (the token in the keyring)."""
        from amrit.connectors import google as gg

        gg.logout()
        self.hub.invalidate()
        self.log.emit("system", "google sign-in removed from this laptop", trigger="you")
        await send({"type": "ok", "message": "Google disconnected on this laptop."})

    async def _m_local(self, params, send, reader) -> None:
        """Turn the local model (Ollama) on or off. Off unloads it from RAM at once; mail,
        file and private questions are then refused instead of going to the cloud."""
        if "on" in params:
            on = bool(params["on"])
            self.router.set_local(on)
            self.files.enabled = on
            from amrit import ollama_ctl

            if on:
                await asyncio.to_thread(ollama_ctl.start)
            else:
                await asyncio.to_thread(self.router.unload_local)
                await asyncio.to_thread(ollama_ctl.stop)
            self.log.emit("system", "local model " + ("on" if on else "OFF: unloaded from RAM; "
                          "mail, file and private questions need it"), trigger="you")
        await send({"type": "local", "on": self.router.local_on, "privacy": self.router.privacy})

    async def _m_privacy(self, params, send, reader) -> None:
        if "on" in params:
            self.router.set_privacy(bool(params["on"]))
            self.files.enabled = self.router.local_on
            self.log.emit("system", f"privacy mode {'ON: local only' if self.router.privacy else 'off'}",
                          trigger="you")
        await send({"type": "privacy", "on": self.router.privacy,
                    "forced_by_config": self.cfg.privacy})

    async def _m_watch(self, params, send, reader) -> None:
        types = set(params.get("types") or [])
        human = bool(params.get("human"))   # add a plain-English line (the Tauri window)
        if human:
            from amrit.humanize import humanize

        def out(ev: dict) -> dict:
            return {**ev, "human": humanize(ev)} if human else ev

        q = self.log.subscribe()
        try:
            for ev in self.log.query(limit=int(params.get("backlog", 10))):
                if not types or ev["type"] in types:
                    await send({"type": "event", "event": out(ev)})
            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), HEARTBEAT_S)
                except asyncio.TimeoutError:
                    await send({"type": "heartbeat"})  # also detects a closed watcher
                    continue
                if not types or ev["type"] in types:
                    await send({"type": "event", "event": out(ev)})
        finally:
            self.log.unsubscribe(q)

    async def _m_setup_state(self, params, send, reader) -> None:
        """What is connected, for the window's setup hints. No secrets, only yes/no."""
        from amrit.connectors import google as gg

        await send({"type": "setup_state", "google_client": gg.client_file().exists(),
                    "google": await asyncio.to_thread(gg.is_connected),
                    "ntfy": bool(self.cfg.ntfy_topic)})

    async def _m_sys_stats(self, params, send, reader) -> None:
        from amrit.robot import sysinfo   # ctypes only, no Qt

        await send({"type": "sys_stats", **await asyncio.to_thread(sysinfo.snapshot)})

    async def _m_log(self, params, send, reader) -> None:
        try:
            events = self.log.query(
                since=params.get("since"), type=params.get("type"),
                run=params.get("run"), limit=int(params.get("limit", 200)),
            )
        except ValueError as e:
            await send({"type": "error", "message": str(e)})
            return
        await send({"type": "events", "events": events})

    async def _m_notify(self, params, send, reader) -> None:
        from amrit.notify import send_ntfy

        msg = str(params.get("message", f"Hello from {bot_name()}"))
        title = str(params.get("title") or bot_name())
        try:
            await asyncio.to_thread(send_ntfy, self.cfg.ntfy_server, self.cfg.ntfy_topic, msg,
                                    title=title)
        except Exception as e:
            status = getattr(getattr(e, "response", None), "status_code", None)
            why = f"HTTP {status}" if status else type(e).__name__
            if isinstance(e, ValueError):
                why = str(e)
            self.log.emit("notify", f"phone push failed: {why}", ok=False, trigger="you")
            await send({"type": "error", "message": f"phone push failed: {why}"})
            return
        self.log.emit("notify", f'phone push: "{msg[:60]}"', trigger="you", channel="ntfy")
        await send({"type": "ok"})

    # ---- memory / projects / files ------------------------------------

    async def _m_memory(self, params, send, reader) -> None:
        action = params.get("action", "list")
        try:
            if action == "add":
                fid = self.memory.add_fact(params["kind"], params["text"])
                self.log.emit("file_write", f"memory: added {params['kind']} #{fid}",
                              trigger="you", target="memory.facts")
            elif action == "edit":
                if not self.memory.edit_fact(int(params["id"]), params["text"]):
                    raise ValueError("no such fact")
                self.log.emit("file_write", f"memory: edited #{params['id']}", trigger="you",
                              target="memory.facts")
            elif action == "remove":
                if not self.memory.remove_fact(int(params["id"])):
                    raise ValueError("no such fact")
                self.log.emit("file_write", f"memory: removed #{params['id']}", trigger="you",
                              target="memory.facts")
            elif action == "forget_summary":
                if not self.memory.remove_summary(int(params["id"])):
                    raise ValueError("no such summary")
        except (KeyError, ValueError) as e:
            await send({"type": "error", "message": str(e)})
            return
        await send({"type": "memory", "facts": self.memory.facts(),
                    "summaries": self.memory.summaries(20), "kinds": list(KINDS)})

    async def _m_chat_end(self, params, send, reader) -> None:
        text = await self.agent.summarize(params.get("messages") or [])
        await send({"type": "ok", "summary": text})

    async def _m_projects(self, params, send, reader) -> None:
        if params.get("scan") or not self.memory.projects():
            await self.scan_projects()
        await send({"type": "projects", "projects": self.memory.projects()})

    async def _m_project_show(self, params, send, reader) -> None:
        hits = self.memory.find_projects(params.get("name", ""))
        exact = [p for p in hits if p["name"].lower() == params.get("name", "").lower()]
        if not (exact or hits):
            await send({"type": "error", "message": "no project by that name (amrit projects --scan)"})
            return
        p = (exact or hits)[0]
        d = await asyncio.to_thread(project_detail, Path(p["path"]))
        await send({"type": "project", "project": p, "detail": d})

    async def _m_files_index(self, params, send, reader) -> None:
        async def progress(msg: str) -> None:
            await send({"type": "progress", "message": msg})

        res = await self.index_files("you", bool(params.get("full")), progress)
        if res.get("busy"):
            await send({"type": "error", "message": "an index run is already going"})
            return
        await send({"type": "done", "result": res})

    async def _m_files_search(self, params, send, reader) -> None:
        q = str(params.get("query", ""))
        run = self.log.new_run("you", f"file search: {q[:40]}")
        self.log.emit("tool_call", f'files.search  "{q[:60]}"', run_id=run, trigger="you",
                      tool="files.search")
        hits = await asyncio.to_thread(self.files.search, q, int(params.get("k", 8)))
        self.log.emit("tool_result", f"{len(hits)} matches", run_id=run, trigger="you",
                      paths=[h["path"] for h in hits])
        await send({"type": "hits", "hits": hits})

    async def _m_files_status(self, params, send, reader) -> None:
        st = self.files.stats()
        st["embeddings"] = await asyncio.to_thread(self.files.embeddings_available)
        st["embed_model"] = self.cfg.embed_model
        await send({"type": "files", **st})

    # ---- connectors ----------------------------------------------------

    async def _connector(self, send, label: str, coro) -> None:
        run = self.log.new_run("you", label)

        async def emit(type: str, summary: str, **kw) -> None:
            self.log.emit(type, summary, run_id=run, trigger="you", **kw)

        try:
            data = await coro(emit)
        except ConnectorError as e:
            await send({"type": "error", "message": str(e)})
            return
        await send({"type": "data", "data": data})

    async def _m_github(self, params, send, reader) -> None:
        await self._connector(send, "github", lambda e: self.hub.github(e, params.get("force")))

    async def _m_leetcode(self, params, send, reader) -> None:
        await self._connector(send, "leetcode",
                              lambda e: self.hub.leetcode(e, params.get("force")))

    async def _m_mail(self, params, send, reader) -> None:
        await self._connector(send, "mail", lambda e: self.hub.mail(
            params.get("query"), int(params.get("n", 15)), e, params.get("force"),
            params.get("account")))

    async def _m_calendar(self, params, send, reader) -> None:
        await self._connector(send, "calendar", lambda e: self.hub.calendar(
            int(params.get("days", 7)), e, params.get("force")))

    async def _m_tasks(self, params, send, reader) -> None:
        await self._connector(send, "tasks", lambda e: self.hub.tasks(e, params.get("force")))

    async def _m_brief(self, params, send, reader) -> None:
        await self._connector(send, "brief", lambda e: self.hub.brief(e, params.get("force")))

    async def _m_morning(self, params, send, reader) -> None:
        """Today's Morning Drop for the window/CLI/chat. {"force": true} builds a new one
        (no phone push unless {"push": true}). {"saved_only": true} never builds one."""
        from amrit import morning as mo

        d = None if params.get("force") else mo.load()
        if d is None and not params.get("saved_only"):
            d = await self.run_morning("you", push=bool(params.get("push")))
        await send({"type": "morning", "data": d})

    async def _m_google_changed(self, params, send, reader) -> None:
        self.hub.invalidate()
        self.log.emit("system", "google sign-in changed", trigger="you")
        await send({"type": "ok"})

    # ---- inbox / scout -------------------------------------------------

    async def _m_health(self, params, send, reader) -> None:
        from amrit.hub import ConnectorError

        try:
            s = await self.hub.health(int(params.get("days", 7)), force=bool(params.get("force")),
                                      privacy=self.router.privacy)
        except ConnectorError as e:
            await send({"type": "error", "message": str(e)})
            return
        await send({"type": "health", "data": s})

    async def _m_inbox(self, params, send, reader) -> None:
        status = params.get("status", "pending")
        cards = self.approvals.list(None if status == "all" else status, int(params.get("limit", 50)))
        for c in cards:
            c["plan"] = actions.plan(c)
            c.pop("nonce", None)
        await send({"type": "cards", "cards": cards})

    async def _m_decide(self, params, send, reader) -> None:
        try:
            res = await self.decide(int(params["id"]), bool(params["yes"]),
                                    params.get("by", "you"), bool(params.get("dry_run")))
        except (KeyError, ValueError) as e:
            await send({"type": "error", "message": str(e)})
            return
        res["card"].pop("nonce", None)
        await send({"type": "decided", **res})

    async def _m_scout(self, params, send, reader) -> None:
        async def fwd(ev):
            await send({"type": "event", "event": ev})

        res = await self.run_scout("you", bool(params.get("dry_run")), fwd)
        if res.get("busy"):
            await send({"type": "error", "message": "the scout is already running"})
            return
        await send({"type": "done", "result": res})

    # ---- timer / robot ---------------------------------------------------

    async def _m_timer(self, params, send, reader) -> None:
        action = params.get("action", "status")
        try:
            if action == "start":
                self.start_timer(float(params.get("minutes", 25)), str(params.get("label", "")),
                                 bool(params.get("focus", True)), params.get("by", "you"))
            elif action == "stop":
                self._end_timer(completed=False)
        except (ValueError, TypeError) as e:
            await send({"type": "error", "message": str(e)})
            return
        await send({"type": "timer", "timer": self.timer_state(),
                    "focus_today_min": self.focus_today_minutes()})

    async def _m_robot_state(self, params, send, reader) -> None:
        """Everything the robot needs to pick a mood, in one cheap call."""
        from datetime import date, timedelta

        soon = (date.today() + timedelta(days=1)).isoformat()
        worried = False
        cached = self.hub._cache.get("tasks")
        if cached:  # only cached data: this call must stay cheap
            worried = any(t.get("due") and t["due"][:10] <= soon for t in cached[1])
        for c in self.approvals.list("pending", 50):
            d = c["payload"].get("deadline")
            if d and d <= soon:
                worried = True
        await send({"type": "robot", "pending": self.approvals.pending_count(),
                    "timer": self.timer_state(), "focus": self.focus_on,
                    "night": self.is_night(), "worried": worried, "privacy": self.router.privacy})

    async def _m_deck(self, params, send, reader) -> None:
        action = str(params.get("action", ""))
        try:
            await self.deck.run(action, params.get("confirm") is True)
        except (ValueError, OSError) as e:
            await send({"type": "error", "message": str(e)})
            return
        await send({"type": "deck", "ok": True, "action": action})

    async def _m_deck_state(self, params, send, reader) -> None:
        await send(await self.deck.state())

    async def _m_deck_screen_set(self, params, send, reader) -> None:
        try:
            await send(self.deck.set_screen_from_phone(params.get("on") is True,
                                                       by=str(params.get("trigger", "app"))))
        except ValueError as e:
            await send({"type": "error", "message": str(e)})

    async def _m_deck_screen(self, params, send, reader) -> None:
        if self.vault.status()["unlocked"]:   # an opened vault file must never reach the phone
            await send({"type": "error", "message": "screen view is paused while the vault is "
                                                    "unlocked: lock the vault on the laptop"})
            return
        try:
            msg = await self.deck.screen(params.get("max_width", 960),
                                         str(params.get("device", "local")))
        except (ValueError, OSError) as e:
            await send({"type": "error", "message": str(e)})
            return
        await send(msg)

    async def _m_capture(self, params, send, reader) -> None:
        """Quick capture: 'task: ...' becomes a card, anything else a memory note."""
        text = str(params.get("text", "")).strip()
        if not text:
            await send({"type": "error", "message": "empty"})
            return
        low = text.lower()
        if low.startswith(("task:", "todo:", "t:")):
            title = text.split(":", 1)[1].strip()
            cid = self.approvals.add("task", title, {"title": title, "due": None, "notes": ""})
            self.log.emit("approval_requested", f'"{title}" → waiting for your yes/no',
                          trigger="robot", card_id=cid)
            await send({"type": "ok", "message": f"Task card #{cid} is in your inbox."})
            return
        fid = self.memory.add_fact("note", text, source="capture")
        self.log.emit("file_write", f"memory: captured note #{fid}", trigger="robot",
                      target="memory.facts")
        await send({"type": "ok", "message": f"Saved note #{fid}."})

    async def _m_agent_hook(self, params, send, reader) -> None:
        """A coding agent's hook fired (see agent_bridge). Log it; maybe ping the phone."""
        p = agent_bridge.clean(params)
        if p is None:
            await send({"type": "error", "message": "agent_hook needs an event"})
            return
        if not self.cfg.agents_enabled:
            await send({"type": "ok", "recorded": False})
            return
        self.claude.apply(p)
        summary = p["message"] or p["event"]
        verb = {"UserPromptSubmit": "started working", "SessionStart": "opened a session",
                "SessionEnd": "closed a session"}.get(p["event"])
        if verb:
            summary = (f"{agent_bridge.SOURCES.get(p['source'], 'Coding agent')} {verb}"
                       + (f" in {p['project']}" if p["project"] else ""))
        ev = self.log.emit("agent_hook", summary, source=p["source"],
                           event=p["event"], project=p["project"], session=p["session"])
        if self._agent_gate.allow(
                p["event"], p["session"],
                enabled=self.cfg.agents_push and bool(self.cfg.ntfy_topic),
                local_only=self.router.privacy, idle_s=agent_bridge.idle_seconds(),
                min_idle_s=self.cfg.agents_idle_seconds, now=time.monotonic()):
            # in the background: the hook must not wait for ntfy
            self._spawn(self._notify(redact(humanize(ev)), trigger="system"))
        await send({"type": "ok", "recorded": True})

    async def _m_hook_install(self, params, send, reader) -> None:
        """`amrit hook install`: a card to add Amrit's hooks to Claude Code's settings.
        Local only (not in REMOTE_ALLOWED or the window's ALLOWED)."""
        try:
            add = agent_bridge.missing_hooks()
        except (ValueError, OSError) as e:
            await send({"type": "error", "message": str(e)})
            return
        if not add:
            await send({"type": "ok", "message": "Claude Code already has Amrit's hooks."})
            return
        card = next((c for c in self.approvals.list("pending", 200)
                     if c["kind"] == "claude_hooks"), None)
        if card is None:
            title = "Add Amrit's hooks to Claude Code settings"
            cid = self.approvals.add("claude_hooks", title, {
                "events": add, "command": agent_bridge.hook_command(),
                "exists": agent_bridge.claude_settings_path().exists()})
            self.log.emit("approval_requested", f'"{title}" → waiting for your yes/no',
                          card_id=cid)
            card = self.approvals.get(cid)
        await send({"type": "ok", "card": card["id"], "plan": actions.plan(card),
                    "message": f"Card #{card['id']} is in your inbox."})

    # ---- skills (learning tracker, docs/SKILLS.md) ------------------------

    def skill_event(self, summary: str, trigger: str = "you") -> None:
        self.log.emit("file_write", f"skills: {summary}", trigger=trigger, target="skills")

    def log_skill_time(self, skill_id: str, minutes, when=None, note="",
                       trigger: str = "you") -> dict:
        skill = skills.log_time(skill_id, minutes, when, note)
        streak = skills.overview()["stats"]["streak"]["current"]
        self.skill_event(f"+{int(minutes)} min {skill['name']} (streak {streak})", trigger)
        return skill

    def change_skill(self, skill_id: str, changes: dict, trigger: str = "you") -> dict:
        was = skills.get(skill_id)["status"]
        skill = skills.update(skill_id, changes)
        if skill["status"] != was:
            self.skill_event(f"finished {skill['name']}" if skill["status"] == "done"
                             else f"{skill['name']} is now {skill['status']}", trigger)
        return skill

    async def _skill(self, send, fn) -> None:
        try:
            result = fn()
        except skills.SkillError as e:
            await send({"type": "error", "message": str(e)})
            return
        await send({"type": "skill", "skill": result})

    async def _m_skill_list(self, params, send, reader) -> None:
        await send({"type": "skills", **skills.overview()})

    async def _m_skill_add(self, params, send, reader) -> None:
        def go():
            skill = skills.add(params.get("name"), params.get("why"),
                               params.get("planned_start"), params.get("target"))
            self.skill_event(f"added {skill['name']}", params.get("trigger", "you"))
            return skill

        await self._skill(send, go)

    async def _m_skill_update(self, params, send, reader) -> None:
        changes = {k: params[k] for k in ("name", "why", "status", "planned_start", "target")
                   if k in params}
        await self._skill(send, lambda: self.change_skill(
            params.get("id"), changes, params.get("trigger", "you")))

    async def _m_skill_delete(self, params, send, reader) -> None:
        try:
            name = skills.delete(params.get("id"))
        except skills.SkillError as e:
            await send({"type": "error", "message": str(e)})
            return
        self.skill_event(f"removed {name}", params.get("trigger", "you"))
        await send({"type": "ok"})

    async def _m_skill_log(self, params, send, reader) -> None:
        await self._skill(send, lambda: self.log_skill_time(
            params.get("id"), params.get("minutes"), params.get("date"), params.get("note"),
            params.get("trigger", "you")))

    async def _m_skill_unlog(self, params, send, reader) -> None:
        await self._skill(send, lambda: skills.unlog(params.get("id"), params.get("date")))

    async def _m_skill_milestone(self, params, send, reader) -> None:
        await self._skill(send, lambda: skills.milestone(
            params.get("id"), params.get("milestone_id"), params.get("done")))

    async def _m_skill_resource(self, params, send, reader) -> None:
        await self._skill(send, lambda: skills.resource(
            params.get("id"), params.get("title"), params.get("url"), params.get("remove_url")))

    async def _m_skill_plan(self, params, send, reader) -> None:
        """5-8 milestones from the quick model (the local one in local-only mode)."""
        replace = params.get("replace") is True
        trigger = params.get("trigger", "you")
        try:
            skill = skills.get(params.get("id"))
            if skill["milestones"] and not replace:
                raise skills.SkillError("this skill already has milestones")
            titles = await self._plan_titles(skill, trigger)
            result = skills.set_plan(skill["id"], titles, replace)
        except (skills.SkillError, ModelError) as e:
            await send({"type": "error", "message": str(e)})
            return
        self.skill_event(f"planned {result['name']}: {len(titles)} milestones", trigger)
        await send({"type": "skill", "skill": result})

    async def _plan_titles(self, skill: dict, trigger: str) -> list[str]:
        run = self.log.new_run(trigger, "skill plan")

        async def emit(type: str, summary: str, **kw) -> None:
            self.log.emit(type, summary, run_id=run, trigger=trigger, **kw)

        msgs = [{"role": "system", "content": skills.PLAN_PROMPT},
                {"role": "user", "content": '<data source="skill">\n'
                 f"Skill: {esc(skill['name'])}\nWhy: {esc(skill['why'])}\n</data>"}]
        info: dict = {}
        raw = "".join([p async for p in self.router.stream("quick", msgs, emit, info)])
        st = info.get("stats")
        if st:   # counted against the daily token budgets
            await emit("model_call", f"{st.provider}/{st.model}  task=skill plan",
                       provider=st.provider, model=st.model, key_label=info.get("key"),
                       prompt_tokens=st.prompt_tokens, output_tokens=st.output_tokens)
        return skills.parse_plan(raw)

    async def _m_shutdown(self, params, send, reader) -> None:
        await send({"type": "ok"})
        self.stop()


def _owner_only(path: Path) -> None:
    """Restrict the token file to the current user (Windows ACL / POSIX mode)."""
    try:
        if os.name == "nt":
            import subprocess

            user = os.environ.get("USERNAME", "")
            if user:
                subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:F"],
                               capture_output=True, timeout=10, creationflags=0x08000000)
        else:
            os.chmod(path, 0o600)
    except Exception:
        pass


def run_foreground() -> None:
    cfg = config.load()
    d = Daemon(cfg)
    try:
        asyncio.run(d.serve_forever())
    except KeyboardInterrupt:
        pass
