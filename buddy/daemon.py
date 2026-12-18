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

from buddy import __version__, config
from buddy.agent import Agent
from buddy.events import EventLog
from buddy.keys import KeyStore
from buddy.router import Router

MAX_LINE = 16 * 1024 * 1024
HEARTBEAT_S = 15


class Daemon:
    def __init__(self, cfg: config.Config, clients: dict | None = None,
                 keys: KeyStore | None = None):
        self.cfg = cfg
        self.log = EventLog(config.db_path(), config.logs_dir())
        self.keys = keys or KeyStore(config.db_path())
        self.router = Router(cfg, self.log, self.keys, clients)
        self.agent = Agent(self.log, self.router)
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
        removed = self.log.prune(self.cfg.retention_days)
        self.log.emit("system", f"daemon started on 127.0.0.1:{port} (v{__version__})",
                      pid=os.getpid(), pruned_events=removed)
        self._spawn(self._daily_prune())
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
            line = await reader.readline()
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
            self.log.emit("notify", f"phone push failed: {e}", ok=False, trigger="you")
            await send({"type": "error", "message": str(e)})
            return
        self.log.emit("notify", f'phone push: "{msg[:60]}"', trigger="you", channel="ntfy")
        await send({"type": "ok"})

    async def _m_shutdown(self, params, send, reader) -> None:
        await send({"type": "ok"})
        self.stop()


def run_foreground() -> None:
    cfg = config.load()
    d = Daemon(cfg)
    try:
        asyncio.run(d.serve_forever())
    except KeyboardInterrupt:
        pass
