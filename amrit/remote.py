"""The phone app's link to the daemon (protocol: docs/PHONE_APP.md).

A small HTTP/1.1 listener bound only to the laptop's Tailscale IPv4. A phone pairs once with a
one-time code and gets a token (only its sha256 is stored, in ~/.amrit/devices.json). After that
it may call the methods in REMOTE_ALLOWED, and nothing else. Refused while local-only mode is on.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from amrit import __version__, config, skills
from amrit.naming import bot_name
from amrit.redact import redact

TAILNET = ipaddress.ip_network("100.64.0.0/10")
REMOTE_ALLOWED = frozenset({
    "status", "robot_state", "brief", "chat", "chat_end", "inbox", "decide", "recipe_list",
    "recipe_run", "job_list", "job_pause", "job_resume", "job_run", "timer", "morning", "watch",
    "log", "deck", "deck_state", "deck_screen", "deck_screen_set", "skill_list", "skill_add",
    "skill_update", "skill_delete", "skill_log", "skill_unlog", "skill_plan", "skill_milestone",
    "skill_resource",
})
# polled every few seconds by the phone: one log line a minute, not one per call
POLLED = frozenset({"deck_state", "deck_screen"})
MAX_DEVICES = 5
MAX_BODY = 64 * 1024
MAX_HEAD = 16 * 1024
MAX_CONNS = 32
READ_TIMEOUT_S = 10
CODE_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
CODE_TTL_S = 600
CODE_TRIES = 5
FAILS = 5               # this many failed auths ...
FAIL_WINDOW_S = 60      # ... within this long ...
BAN_S = 600             # ... get the IP refused for this long
CHECK_S = 60            # how often Tailscale is looked for
SEEN_EVERY_S = 60       # last_seen is not rewritten more often than this
CARD_STATUSES = {"pending", "approved", "rejected", "done", "failed", "expired", "all"}
OFF_NO_TAILSCALE = "Tailscale not running"

_REASONS = {200: "OK", 400: "Bad Request", 401: "Unauthorized", 403: "Forbidden",
            404: "Not Found", 405: "Method Not Allowed", 409: "Conflict",
            413: "Content Too Large", 429: "Too Many Requests", 503: "Service Unavailable"}


def tailscale_exe() -> str | None:
    found = shutil.which("tailscale")
    if found:
        return found
    fallback = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tailscale" / "tailscale.exe"
    return str(fallback) if fallback.exists() else None


def tailscale_ip() -> str | None:
    """This laptop's Tailscale IPv4, or None when Tailscale is missing or not running."""
    exe = tailscale_exe()
    if not exe:
        return None
    try:
        res = subprocess.run([exe, "ip", "-4"], capture_output=True, text=True, timeout=5,
                             creationflags=0x08000000 if os.name == "nt" else 0)
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    for line in res.stdout.split():
        if in_tailnet(line):
            return line
    return None


def in_tailnet(ip: str) -> bool:
    try:
        return ipaddress.ip_address(ip) in TAILNET
    except ValueError:
        return False


def devices_path() -> Path:
    return config.home() / "devices.json"


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()


class DeviceStore:
    """devices.json: [{id, device, token_sha256, paired, last_seen}]. Read on every use."""

    def __init__(self, owner_only):
        self._owner_only = owner_only

    def load(self) -> list[dict]:
        try:
            data = json.loads(devices_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [d for d in data if isinstance(d, dict) and d.get("id") and d.get("token_sha256")] \
            if isinstance(data, list) else []

    def save(self, devices: list[dict]) -> None:
        tmp = devices_path().with_suffix(".tmp")
        tmp.write_text(json.dumps(devices, indent=1), encoding="utf-8")
        self._owner_only(tmp)   # before the rename, so the real file is never open to others
        os.replace(tmp, devices_path())

    def public(self) -> list[dict]:
        return [{k: d.get(k) for k in ("id", "device", "paired", "last_seen")}
                for d in self.load()]

    def add(self, device: str) -> tuple[str, str]:
        devices = self.load()
        token = secrets.token_urlsafe(32)
        number = max((int(d["id"][1:]) for d in devices if d["id"][1:].isdigit()), default=0) + 1
        devices.append({"id": f"d{number}", "device": device, "token_sha256": _hash(token),
                        "paired": _now(), "last_seen": None})
        self.save(devices)
        return f"d{number}", token

    def find(self, token: str) -> str | None:
        """The device id this token belongs to; also notes that it was seen."""
        want = _hash(token)
        devices = self.load()
        hit = None
        for d in devices:
            if hmac.compare_digest(str(d["token_sha256"]).encode(), want.encode()):
                hit = d
        if hit is None:
            return None
        try:
            seen = datetime.fromisoformat(hit["last_seen"]).timestamp()
        except (TypeError, ValueError):
            seen = 0
        if time.time() - seen >= SEEN_EVERY_S:
            hit["last_seen"] = _now()
            try:
                self.save(devices)
            except OSError:
                pass
        return hit["id"]

    def revoke(self, device_id: str) -> bool:
        devices = self.load()
        keep = [d for d in devices if d["id"] != device_id]
        if len(keep) == len(devices):
            return False
        self.save(keep)
        return True


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def remote_params(method: str, p: dict) -> dict:
    """Only the parameters the phone is meant to send reach the handler. Raises ValueError."""
    def number(key: str, default: int, low: int, high: int) -> int:
        try:
            return min(high, max(low, int(p.get(key, default))))
        except (TypeError, ValueError, OverflowError):
            raise ValueError(f"bad {key}") from None

    def messages() -> list[dict]:
        raw = p.get("messages")
        return [m for m in raw if isinstance(m, dict)] if isinstance(raw, list) else []

    if method.startswith("skill_"):
        return _skill_params(method, p)
    if method == "chat":
        task = p.get("task")
        return {"messages": messages(), "trigger": "app",
                **({"task": task} if isinstance(task, str) else {})}
    if method == "chat_end":
        return {"messages": messages()}
    if method == "brief":
        return {"force": p.get("force") is True}
    if method == "inbox":
        status = p.get("status", "pending")
        if not isinstance(status, str) or status not in CARD_STATUSES:
            raise ValueError("bad status")
        return {"status": status, "limit": number("limit", 50, 1, 200)}
    if method == "decide":
        # "false" is a truthy string: only a real true/false may approve a card
        if not isinstance(p.get("yes"), bool) or "id" not in p:
            raise ValueError("decide needs id and yes (true or false)")
        return {"id": number("id", 0, 0, 2**62), "yes": p["yes"], "by": "app",
                "dry_run": p.get("dry_run") is True}
    if method == "recipe_run":
        return {"name": str(p.get("name", ""))}
    if method in ("job_pause", "job_resume", "job_run"):
        return {"id": str(p.get("id", ""))}
    if method == "timer":
        out = {k: p[k] for k in ("action", "minutes", "focus") if k in p}
        return {**out, "label": str(p.get("label", "")), "by": "app"}
    if method == "morning":
        return {"saved_only": True}   # never builds a new drop or pushes one
    if method == "watch":
        types = p.get("types")
        return {"types": [t for t in types if isinstance(t, str)] if isinstance(types, list) else [],
                "backlog": number("backlog", 10, 0, 200), "human": True}
    if method == "log":
        out = {k: p[k] for k in ("since", "type") if isinstance(p.get(k), str)}
        if p.get("run") is not None:
            out["run"] = number("run", 0, 0, 2**62)
        return {**out, "limit": number("limit", 200, 1, 500)}
    if method == "deck":
        return {"action": str(p.get("action", "")), "confirm": p.get("confirm") is True}
    if method == "deck_screen":
        return {"max_width": number("max_width", 960, 320, 1280)}
    if method == "deck_screen_set":
        return {"on": p.get("on") is True}
    return {}   # status, robot_state, recipe_list, job_list, deck_state


def _skill_params(method: str, p: dict) -> dict:
    """Strict: the types and lengths of docs/SKILLS.md, checked here and again in skills.py."""
    out: dict = {"trigger": "app"}
    if method == "skill_list":
        return {}

    def ident(key: str, letter: str) -> str:
        value = p.get(key)
        if not isinstance(value, str) or not re.fullmatch(letter + r"\d{1,6}", value):
            raise ValueError(f"bad {key}")
        return value

    def words(key: str, limit: int, required: bool = False) -> None:
        if required or p.get(key) is not None:
            skills.text(p.get(key), key, limit, required)
            out[key] = p[key]

    def when(key: str, required: bool = False) -> None:
        if required or p.get(key) not in (None, ""):
            out[key] = skills.day(p.get(key), key).isoformat()

    if method != "skill_add":
        out["id"] = ident("id", "s")
    if method in ("skill_add", "skill_update"):
        words("name", skills.MAX_NAME, method == "skill_add")
        words("why", skills.MAX_WHY)
        when("planned_start")
        when("target")
        if method == "skill_update":
            if "target" in p and p["target"] in (None, ""):
                out["target"] = None          # clears it
            if p.get("status") is not None:
                if p["status"] not in skills.STATUSES:
                    raise ValueError("bad status")
                out["status"] = p["status"]
    elif method == "skill_log":
        out["minutes"] = skills.minutes_value(p.get("minutes"))
        when("date")
        words("note", skills.MAX_NOTE)
    elif method == "skill_unlog":
        when("date", True)
    elif method == "skill_plan":
        out["replace"] = p.get("replace") is True
    elif method == "skill_milestone":
        if not isinstance(p.get("done"), bool):
            raise ValueError("done must be true or false")
        out.update(milestone_id=ident("milestone_id", "m"), done=p["done"])
    elif method == "skill_resource":
        if p.get("remove_url") is not None:
            out["remove_url"] = skills.url(p["remove_url"])
        else:
            words("title", skills.MAX_TITLE, True)
            out["url"] = skills.url(p.get("url"))
    return out


class RemoteLink:
    """The listener plus pairing. `find_ip` and `peer_ok` are attributes so tests can
    bind to 127.0.0.1; nothing in the running daemon changes them."""

    def __init__(self, daemon, owner_only):
        self.d = daemon
        self.devices = DeviceStore(owner_only)
        self.find_ip = tailscale_ip
        self.peer_ok = in_tailnet
        self.address: tuple[str, int] | None = None
        self._server: asyncio.base_events.Server | None = None
        self._lock = asyncio.Lock()
        self._off_logged = ""
        self._code: dict | None = None                       # memory only
        self._fails: dict[str, list[float]] = {}
        self._banned: dict[str, float] = {}
        self._conns: set[asyncio.Task] = set()
        self._streams: list[tuple[str, asyncio.Event]] = []  # (device id, revoked)
        self._polled: dict[tuple[str, str], float] = {}      # (device, method) -> last logged

    # ---- listener ------------------------------------------------------

    async def run(self) -> None:
        while True:
            try:
                await self.refresh()
            except Exception as e:
                self.d.log.emit("error", f"phone app link: {type(e).__name__}: {str(e)[:160]}",
                                ok=False)
            await asyncio.sleep(CHECK_S)

    async def refresh(self) -> None:
        """Start, stop or move the listener so it matches Tailscale right now."""
        if not self.d.cfg.remote_enabled:
            return
        async with self._lock:
            ip = await asyncio.to_thread(self.find_ip)
            if ip and self.address and self.address[0] == ip:
                return
            await self._stop_server()
            if not ip:
                self._log_off(OFF_NO_TAILSCALE)
                return
            try:
                self._server = await asyncio.start_server(
                    self._accept, ip, self.d.cfg.remote_port, limit=MAX_HEAD)
            except OSError as e:
                self._log_off(f"could not listen on {ip}:{self.d.cfg.remote_port} "
                              f"({type(e).__name__})")
                return
            self.address = (ip, self._server.sockets[0].getsockname()[1])
            self._off_logged = ""
            self.d.log.emit("system", f"phone app link on {ip}:{self.address[1]}")

    def _log_off(self, why: str) -> None:
        if why != self._off_logged:   # once, not every minute
            self._off_logged = why
            self.d.log.emit("system", f"phone app link off: {why}")

    async def _stop_server(self) -> None:
        server, self._server, self.address = self._server, None, None
        if server is None:
            return
        server.close()
        for task in list(self._conns):
            task.cancel()
        try:
            await asyncio.wait_for(server.wait_closed(), 2)
        except asyncio.TimeoutError:
            pass

    async def close(self) -> None:
        async with self._lock:
            await self._stop_server()

    def state_line(self) -> str:
        n = len(self.devices.load())
        if self.address:
            link = f"link on {self.address[0]}:{self.address[1]}"
            if self.d.router.privacy:
                link += " (refusing calls: local-only)"
        elif not self.d.cfg.remote_enabled:
            link = "link off ([remote] enabled = false)"
        else:
            link = f"link off ({self._off_logged or OFF_NO_TAILSCALE})"
        return f"Phone app: {n} paired device{'s' * (n != 1)}; {link}"

    # ---- pairing -------------------------------------------------------

    def new_code(self) -> dict:
        """A one-time pairing code for the QR. Raises ValueError with the reason it can't."""
        if self.d.router.privacy:
            raise ValueError("local-only mode is on, so the phone link is off (amrit privacy off)")
        if not self.d.cfg.remote_enabled:
            raise ValueError("the phone app link is turned off ([remote] enabled = false)")
        if self.address is None:
            raise ValueError(f"the phone app link is off: {self._off_logged or OFF_NO_TAILSCALE}")
        if len(self.devices.load()) >= MAX_DEVICES:
            raise ValueError(f"{MAX_DEVICES} devices are paired already: amrit phone revoke <id>")
        code = "".join(secrets.choice(CODE_CHARS) for _ in range(8))
        expires = time.time() + CODE_TTL_S
        self._code = {"code": code, "expires": expires, "tries": 0}
        host, port = self.address
        text = (f"amrit://pair?h={host}&p={port}&c={code}"
                f"&n={quote(socket.gethostname(), safe='')}")
        return {"code": code, "qr_text": text, "host": host, "port": port, "expires": expires}

    def _check_code(self, given: str) -> bool:
        c = self._code
        if c is None or time.time() > c["expires"]:
            self._code = None
            return False
        if hmac.compare_digest(given.strip().upper().encode("utf-8", "replace"),
                               c["code"].encode()):
            return True
        c["tries"] += 1
        if c["tries"] >= CODE_TRIES:
            self._code = None
        return False

    def revoke(self, device_id: str) -> bool:
        if not self.devices.revoke(device_id):
            return False
        for owner, revoked in self._streams:
            if owner == device_id:
                revoked.set()
        self.d.log.emit("system", f"phone app: removed device {device_id}", trigger="you")
        return True

    # ---- bans ----------------------------------------------------------

    def _is_banned(self, ip: str) -> bool:
        until = self._banned.get(ip, 0)
        if until and time.monotonic() >= until:
            del self._banned[ip]
            return False
        return bool(until)

    def _failed(self, ip: str) -> None:
        now = time.monotonic()
        recent = [t for t in self._fails.get(ip, []) if now - t < FAIL_WINDOW_S] + [now]
        self._fails[ip] = recent
        if len(recent) >= FAILS:
            del self._fails[ip]
            self._banned[ip] = now + BAN_S
            self.d.log.emit("system", f"phone app: too many bad tries from {ip}, refused for "
                            f"{BAN_S // 60} min", ok=False, trigger="app")

    # ---- HTTP ----------------------------------------------------------

    async def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        try:
            peer = writer.get_extra_info("peername")
            ip = str(peer[0]) if peer else ""
            if not self.peer_ok(ip) or len(self._conns) >= MAX_CONNS:
                return   # closed without a word
            self._conns.add(task)
            await self._serve(ip, reader, writer)
        except (ConnectionError, asyncio.IncompleteReadError, asyncio.TimeoutError):
            pass
        except asyncio.CancelledError:
            pass   # the link is stopping
        except Exception as e:  # never let one bad request kill the listener
            self.d.log.emit("error", f"phone app link: {type(e).__name__}: {str(e)[:160]}",
                            ok=False, trigger="app")
        finally:
            self._conns.discard(task)
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    async def _reply(self, writer, status: int, body: dict) -> None:
        data = json.dumps(body).encode("utf-8")
        writer.write((f"HTTP/1.1 {status} {_REASONS[status]}\r\nContent-Type: application/json\r\n"
                      f"Content-Length: {len(data)}\r\nConnection: close\r\n\r\n").encode() + data)
        await writer.drain()

    async def _discard(self, reader, writer) -> None:
        """Take in (a bounded part of) a refused body: closing on unread data resets the
        connection and the phone never sees why."""
        async def drain_input() -> None:
            left = 1024 * 1024
            while left > 0 and (chunk := await reader.read(65536)):
                left -= len(chunk)

        writer.write_eof()
        try:
            await asyncio.wait_for(drain_input(), 2)
        except asyncio.TimeoutError:
            pass

    async def _read_request(self, reader) -> tuple[str, str, dict, bytes] | tuple[int, str]:
        """(method, path, headers, body), or (status, error) for a request we won't take."""
        try:
            head = await reader.readuntil(b"\r\n\r\n")
        except asyncio.LimitOverrunError:
            return 413, "headers too large"
        lines = head[:-4].decode("latin-1").split("\r\n")
        parts = lines[0].split(" ")
        if len(parts) != 3 or not parts[2].startswith("HTTP/1."):
            return 400, "bad request"
        headers: dict[str, str] = {}
        for line in lines[1:]:
            name, sep, value = line.partition(":")
            name = name.strip().lower()
            if not sep or (name == "content-length" and name in headers):
                return 400, "bad request"
            headers[name] = value.strip()
        if "transfer-encoding" in headers:
            return 400, "chunked requests are not accepted"
        length = headers.get("content-length", "0")
        if not (length.isascii() and length.isdigit()):
            return 400, "bad request"
        if len(length) > 9 or int(length) > MAX_BODY:
            return 413, "body too large"
        return parts[0], parts[1], headers, await reader.readexactly(int(length))

    async def _serve(self, ip: str, reader, writer) -> None:
        req = await asyncio.wait_for(self._read_request(reader), READ_TIMEOUT_S)
        if len(req) == 2:
            await self._reply(writer, req[0], {"error": req[1]})
            await self._discard(reader, writer)
            return
        verb, path, headers, body = req
        if self._is_banned(ip):
            await self._reply(writer, 429, {"error": "too many tries"})
            return
        if self.d.router.privacy:
            await self._reply(writer, 503, {"error": "local-only"})
            return
        routes = {"/v1/pair": "POST", "/v1/call": "POST", "/v1/methods": "GET"}
        if path not in routes:
            await self._reply(writer, 404, {"error": "not found"})
            return
        if verb != routes[path]:
            await self._reply(writer, 405, {"error": "wrong method"})
            return
        data: dict = {}
        if verb == "POST":
            try:
                data = json.loads(body)
                if not isinstance(data, dict):
                    raise ValueError
            except (ValueError, RecursionError):
                await self._reply(writer, 400, {"error": "bad JSON"})
                return
        if path == "/v1/pair":
            await self._pair(ip, data, writer)
            return
        scheme, _, token = headers.get("authorization", "").partition(" ")
        device = self.devices.find(token.strip()) if scheme.lower() == "bearer" and token else None
        if device is None:
            self._failed(ip)
            await self._reply(writer, 401, {"error": "unpaired"})
            return
        if path == "/v1/methods":
            self._log_call(device, "methods")
            await self._reply(writer, 200, {"methods": sorted(REMOTE_ALLOWED), "name": bot_name(),
                                            "version": __version__})
            return
        await self._call(device, data, reader, writer)

    async def _pair(self, ip: str, data: dict, writer) -> None:
        code, name = data.get("code"), data.get("device")
        if not isinstance(code, str) or not isinstance(name, str):
            await self._reply(writer, 400, {"error": "pair needs code and device"})
            return
        if not self._check_code(code):
            self._failed(ip)
            await self._reply(writer, 401, {"error": "bad code"})
            return
        if len(self.devices.load()) >= MAX_DEVICES:
            await self._reply(writer, 409, {"error": "too many devices"})
            return
        self._code = None   # one use
        name = redact("".join(c for c in name if c.isprintable()).strip())[:40] or "phone"
        device_id, token = self.devices.add(name)
        self.d.log.emit("system", f'phone app: paired "{name}" ({device_id})', trigger="app")
        await self._reply(writer, 200, {"token": token, "device_id": device_id, "name": bot_name()})

    def _log_call(self, device: str, method: str) -> None:
        self.d.log.emit("system", f"phone app: {method}", trigger="app", method=method,
                        device=device)

    async def _call(self, device: str, data: dict, reader, writer) -> None:
        method, params = data.get("method"), data.get("params")
        if params is None:
            params = {}
        if not isinstance(method, str) or not isinstance(params, dict):
            await self._reply(writer, 400, {"error": "need method and params"})
            return
        if method not in REMOTE_ALLOWED:
            await self._reply(writer, 403, {"error": "method not allowed"})
            return
        try:
            params = remote_params(method, params)
        except ValueError as e:
            await self._reply(writer, 400, {"error": str(e)})
            return
        if method == "deck_screen":
            params["device"] = device   # set here, so a phone can't pick another's frame budget
        if method in POLLED:
            now = time.monotonic()
            if now - self._polled.get((device, method), -60.0) >= 60:
                self._polled[(device, method)] = now
                self._log_call(device, method)
        elif method != "deck":          # the deck logs each action by name
            self._log_call(device, method)
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/x-ndjson\r\n"
                     b"Transfer-Encoding: chunked\r\nCache-Control: no-store\r\n"
                     b"Connection: close\r\n\r\n")
        await writer.drain()
        gone, revoked = asyncio.Event(), asyncio.Event()

        async def send(msg: dict) -> None:
            # checked per line, so local-only and revoke also cut a stream that is running
            if gone.is_set() or revoked.is_set() or writer.is_closing() or self.d.router.privacy:
                raise ConnectionResetError("phone link closed")
            line = (json.dumps(msg, ensure_ascii=False, default=str) + "\n").encode("utf-8")
            writer.write(f"{len(line):x}\r\n".encode() + line + b"\r\n")
            await writer.drain()

        async def handle() -> None:
            try:
                await getattr(self.d, f"_m_{method}")(params, send, reader)
            except (ConnectionError, asyncio.IncompleteReadError):
                pass   # the phone went away
            except Exception as e:
                self.d.log.emit("error", f"phone app {method}: {type(e).__name__}: {e}", ok=False,
                                trigger="app")
                try:
                    await send({"type": "error", "message": redact(f"{type(e).__name__}: {e}")})
                except ConnectionError:
                    pass

        async def until_gone() -> None:
            try:
                while await reader.read(4096):
                    pass
            except ConnectionError:
                pass
            gone.set()

        stream = (device, revoked)
        self._streams.append(stream)
        handler, watcher = asyncio.create_task(handle()), asyncio.create_task(until_gone())
        try:
            await asyncio.wait({handler, watcher}, return_when=asyncio.FIRST_COMPLETED)
            # only watch is cut off: stopping a card action or a job half way would break it
            if not handler.done() and method == "watch":
                handler.cancel()
                return
            await asyncio.shield(handler)
            if not (gone.is_set() or revoked.is_set() or self.d.router.privacy):
                writer.write(b"0\r\n\r\n")
                await writer.drain()
        finally:
            watcher.cancel()
            if method == "watch":
                handler.cancel()
                await asyncio.gather(handler, return_exceptions=True)
            elif not handler.done():   # link stopping: let the action finish, send nothing more
                gone.set()
                self.d._tasks.add(handler)
                handler.add_done_callback(self.d._task_done)
            self._streams.remove(stream)
