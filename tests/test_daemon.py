"""End to end: real daemon over TCP, fake model, real client."""

import asyncio

from amrit import client, config
from amrit.daemon import Daemon
from amrit.keys import KeyStore
from tests.fakes import DictBackend
from amrit.llm import CallStats, ModelError


class FakeModel:
    provider = "fake"
    model = "echo"

    def __init__(self, fail=False):
        self.fail = fail
        self._stats = CallStats("fake", "echo")

    @property
    def last_stats(self):
        return self._stats

    async def stream(self, messages):
        if self.fail:
            raise ModelError("model is down")
        for word in ["hello ", "there"]:
            yield word
        self._stats = CallStats("fake", "echo", prompt_tokens=5, output_tokens=2, duration_s=0.01)


def run_with_daemon(fn, fail=False):
    async def main():
        config.ensure_home()
        d = Daemon(config.load(), clients={"ollama": FakeModel(fail)},
                   keys=KeyStore(config.db_path(), DictBackend()))
        await d.start()
        try:
            return await fn()
        finally:
            await d.close()

    return asyncio.run(main())


def test_ping_and_status():
    async def fn():
        assert await client.is_running()
        st = await client.call("status")
        assert st["privacy"] is False

    run_with_daemon(fn)


def test_rejects_wrong_token():
    async def fn():
        state = client.read_state()
        r, w = await asyncio.open_connection("127.0.0.1", state["port"])
        w.write(b'{"token": "wrong", "method": "status"}\n')
        await w.drain()
        line = await r.readline()
        w.close()
        return line

    assert b"unauthorized" in run_with_daemon(fn)


def test_chat_streams_and_logs():
    async def fn():
        msgs = [m async for m in client.stream(
            "chat", {"messages": [{"role": "user", "content": "hi"}]})]
        kinds = [m["type"] for m in msgs]
        assert kinds.count("chunk") == 2
        done = msgs[-1]
        assert done["type"] == "done" and done["text"] == "hello there"
        log = await client.call("log", {"run": done["run_id"]})
        types = [e["type"] for e in log["events"]]
        assert types == ["user_input", "plan", "plan", "model_call"]  # tool choice, then model route
        assert log["events"][3]["data"]["output_tokens"] == 2

    run_with_daemon(fn)


def test_chat_model_error_is_logged():
    async def fn():
        msgs = [m async for m in client.stream(
            "chat", {"messages": [{"role": "user", "content": "hi"}]})]
        assert msgs[-1]["type"] == "error"
        log = await client.call("log", {"type": "error"})
        assert "model is down" in log["events"][-1]["summary"]

    run_with_daemon(fn, fail=True)


def test_watch_receives_live_events():
    async def fn():
        got = []

        async def watcher():
            async for m in client.stream("watch", {"backlog": 0}):
                if m["type"] == "event":
                    got.append(m["event"])
                    if m["event"]["type"] == "model_call":
                        return

        task = asyncio.create_task(watcher())
        await asyncio.sleep(0.2)
        async for _ in client.stream("chat", {"messages": [{"role": "user", "content": "yo"}]}):
            pass
        await asyncio.wait_for(task, 5)
        assert [e["type"] for e in got] == ["user_input", "plan", "plan", "model_call"]  # tool choice, then model route

    run_with_daemon(fn)


def test_window_helpers_for_the_tauri_app(monkeypatch):
    from amrit.connectors import google as gg

    monkeypatch.setattr(gg, "is_connected", lambda: False)

    async def fn():
        st = await client.call("setup_state")
        assert st["type"] == "setup_state" and st["google"] is False and "ntfy" in st
        assert set(await client.call("sys_stats")) >= {"type", "cpu", "mem", "battery"}
        async for m in client.stream("watch", {"backlog": 5, "human": True}):
            if m["type"] == "event":
                assert isinstance(m["event"]["human"], str) and m["event"]["human"]
                break

    run_with_daemon(fn)
