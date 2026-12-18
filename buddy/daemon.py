"""The always-running core. CLI, robot and voice all talk to it, so they share
one memory, one log and one approval queue.

Transport: TCP on 127.0.0.1 only, newline-delimited JSON. Every request must carry
the random token the daemon writes to ~/.buddy/daemon.json at start, so other
programs and websites can't drive Buddy.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import os
import secrets
import time
from pathlib import Path

from buddy import __version__, config
from buddy.agent import Agent
from buddy.events import EventLog
from buddy.files import FileIndex
from buddy import actions, phone
from buddy.approvals import Approvals
from buddy.hub import ConnectorError, Hub, brief_text
from buddy.scout import Scout
from buddy.keys import KeyStore
from buddy.memory import KINDS, Memory
from buddy.projects import find_repos, project_detail, scan_repo
from buddy.router import Router

MAX_LINE = 16 * 1024 * 1024
HEARTBEAT_S = 15


class Daemon:
    def __init__(self, cfg: config.Config, clients: dict | None = None,
                 keys: KeyStore | None = None):
        self.cfg = cfg
        from buddy.redact import add_secret

        add_secret(cfg.ntfy_topic)
        self.log = EventLog(config.db_path(), config.logs_dir())
        self.keys = keys or KeyStore(config.db_path())
        self.router = Router(cfg, self.log, self.keys, clients)
        self.memory = Memory(self.log._db, self.log._lock)
        self.files = FileIndex(self.log._db, self.log._lock, cfg.file_roots, cfg.ollama_url,
                               cfg.embed_model)
        self.hub = Hub(cfg, self.keys, self.log)
        self.approvals = Approvals(self.log._db, self.log._lock)
        self.scout = Scout(cfg, self.router, self.keys, self.approvals, self.memory, self.hub,
                           self.log)
        self.agent = Agent(self.log, self.router, self.memory, self.files,
                           cfg.allow_cloud_snippets, self.hub, self.approvals)
        self._scout_lock = asyncio.Lock()
        self._index_lock = asyncio.Lock()
        self.token = secrets.token_urlsafe(32)
        self.started = time.time()
        self._server: asyncio.base_events.Server | None = None
        self._stop = asyncio.Event()
        self._tasks: set[asyncio.Task] = set()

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
        if self.cfg.ntfy_topic and self.cfg.phone_approvals:
            self._spawn(self._phone_loop())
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
        t.add_done_callback(self._tasks.discard)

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
                if self._due("brief", self.cfg.brief_hour):
                    await self._push_brief()
                if self._due("scout", self.cfg.scout_hour):
                    await self.run_scout("schedule")
                if self._due("checkin", self.cfg.checkin_hour):
                    await self._push_checkin()
            except Exception as e:
                self.log.emit("error", f"scheduler: {type(e).__name__}: {e}", ok=False,
                              trigger="schedule")
            await asyncio.sleep(300)

    async def _notify(self, message: str, title: str = "Buddy", trigger: str = "schedule") -> None:
        if not self.cfg.ntfy_topic:
            return
        from buddy.notify import send_ntfy

        try:
            await asyncio.to_thread(send_ntfy, self.cfg.ntfy_server, self.cfg.ntfy_topic,
                                    message[:3500], title=title)
            self.log.emit("notify", f'phone push: "{title}"', trigger=trigger, channel="ntfy")
        except Exception as e:
            status = getattr(getattr(e, "response", None), "status_code", None)
            self.log.emit("notify", f"phone push failed: {status or type(e).__name__}",
                          ok=False, trigger=trigger)

    async def _push_brief(self) -> None:
        b = await self.hub.brief(force=True)
        pending = self.approvals.pending_count()
        text = brief_text(b) + (f"\n\n📋 {pending} cards waiting: buddy inbox" if pending else "")
        await self._notify(text, "☀️ Your morning brief")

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
        if res["cards"] and self.cfg.ntfy_topic:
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
                await self._notify(f"{len(res['cards'])} new hackathon cards: buddy inbox",
                                   "📋 Hackathon scout", trigger)
        return res

    async def decide(self, card_id: int, yes: bool, by: str, dry_run: bool = False) -> dict:
        card = self.approvals.get(card_id)
        if card is None or card["status"] != "pending":
            raise ValueError("no such card" if card is None else f"card #{card_id} is {card['status']}")
        if dry_run:
            return {"card": card, "plan": actions.plan(card), "dry_run": True}
        card = self.approvals.decide(card_id, yes, by)
        run = self.log.new_run(by if by in ("you", "robot", "voice") else "system",
                               f"card #{card_id} {'yes' if yes else 'no'}")

        async def emit(type: str, summary: str, **kw) -> None:
            self.log.emit(type, summary, run_id=run, trigger="you", **kw)

        await emit("approval_answer", f'{"YES" if yes else "NO"} → "{card["title"]}" (via {by})',
                   card_id=card_id, answer=yes)
        if not yes:
            return {"card": card, "status": "rejected"}
        status, result = await actions.execute(card, config.home(), emit, self.scout.starter_idea)
        self.approvals.finish(card_id, status, result)
        self.hub.invalidate("tasks")
        self.hub.invalidate("cal")
        return {"card": self.approvals.get(card_id), "status": status, "result": result}

    async def _phone_loop(self) -> None:
        since = self.router.settings.get("phone_since", "10m")
        while True:
            try:
                replies, since = await asyncio.to_thread(
                    phone.poll_replies, self.cfg.ntfy_server, self.cfg.ntfy_topic, since)
                self.router.settings.set("phone_since", since)
                for yes, cid, nonce in replies:
                    card = self.approvals.get(cid)
                    if not card or card["status"] != "pending" or not hmac.compare_digest(
                            card["nonce"], nonce):
                        continue
                    await self.decide(cid, yes, "phone")
            except Exception:
                pass  # offline or ntfy hiccup: try again next round
            await asyncio.sleep(20)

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
            self.log.prune(self.cfg.retention_days)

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
        await self.agent.chat(clean, params.get("trigger", "you"), send, task=task)

    async def _m_privacy(self, params, send, reader) -> None:
        if "on" in params:
            self.router.set_privacy(bool(params["on"]))
            self.log.emit("system", f"privacy mode {'ON: local only' if self.router.privacy else 'off'}",
                          trigger="you")
        await send({"type": "privacy", "on": self.router.privacy,
                    "forced_by_config": self.cfg.privacy})

    async def _m_watch(self, params, send, reader) -> None:
        types = set(params.get("types") or [])
        q = self.log.subscribe()
        try:
            for ev in self.log.query(limit=int(params.get("backlog", 10))):
                if not types or ev["type"] in types:
                    await send({"type": "event", "event": ev})
            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), HEARTBEAT_S)
                except asyncio.TimeoutError:
                    await send({"type": "heartbeat"})  # also detects a closed watcher
                    continue
                if not types or ev["type"] in types:
                    await send({"type": "event", "event": ev})
        finally:
            self.log.unsubscribe(q)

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
        from buddy.notify import send_ntfy

        msg = str(params.get("message", "Hello from Buddy"))
        title = str(params.get("title", "Buddy"))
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
            await send({"type": "error", "message": "no project by that name (buddy projects --scan)"})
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
            params.get("query"), int(params.get("n", 15)), e, params.get("force")))

    async def _m_calendar(self, params, send, reader) -> None:
        await self._connector(send, "calendar", lambda e: self.hub.calendar(
            int(params.get("days", 7)), e, params.get("force")))

    async def _m_tasks(self, params, send, reader) -> None:
        await self._connector(send, "tasks", lambda e: self.hub.tasks(e, params.get("force")))

    async def _m_brief(self, params, send, reader) -> None:
        await self._connector(send, "brief", lambda e: self.hub.brief(e, params.get("force")))

    async def _m_google_changed(self, params, send, reader) -> None:
        self.hub.invalidate()
        self.log.emit("system", "google sign-in changed", trigger="you")
        await send({"type": "ok"})

    # ---- inbox / scout -------------------------------------------------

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
