"""Thin client used by the CLI (and later the robot and voice) to talk to the daemon."""

from __future__ import annotations

import asyncio
import json
from typing import AsyncIterator

from akshaya.naming import bot_name
from akshaya import config


class DaemonNotRunning(RuntimeError):
    pass


def read_state() -> dict | None:
    try:
        return json.loads(config.state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


async def stream(method: str, params: dict | None = None) -> AsyncIterator[dict]:
    """Send one request and yield every message the daemon sends back."""
    state = read_state()
    if not state:
        raise DaemonNotRunning(f"{bot_name()}'s daemon isn't running. Start it: akshaya daemon start")
    try:
        reader, writer = await asyncio.open_connection(
            "127.0.0.1", state["port"], limit=16 * 1024 * 1024
        )
    except OSError as e:
        raise DaemonNotRunning(
            f"{bot_name()}'s daemon isn't answering. Start it: akshaya daemon start"
        ) from e
    try:
        req = {"token": state["token"], "method": method, "params": params or {}}
        writer.write((json.dumps(req) + "\n").encode("utf-8"))
        await writer.drain()
        while True:
            line = await reader.readline()
            if not line:
                return
            yield json.loads(line)
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass


async def call(method: str, params: dict | None = None) -> dict:
    """Request with a single reply."""
    gen = stream(method, params)
    try:
        async for msg in gen:
            return msg
    finally:
        await gen.aclose()  # close the socket now, not whenever GC gets to it
    raise DaemonNotRunning("daemon closed the connection")


async def is_running() -> bool:
    try:
        msg = await asyncio.wait_for(call("ping"), 3)
        return msg.get("type") == "pong"
    except (DaemonNotRunning, OSError, asyncio.TimeoutError, ValueError):
        return False
