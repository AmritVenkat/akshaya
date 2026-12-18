"""End to end: real daemon over TCP, fake model, real client."""

import asyncio

from buddy import client, config
from buddy.daemon import Daemon
from buddy.llm import CallStats, ModelError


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
        d = Daemon(config.load(), model_factory=lambda c: FakeModel(fail))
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
        assert st["model"] == "fake/echo"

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
        assert types == ["user_input", "model_call"]
        assert log["events"][1]["data"]["output_tokens"] == 2

    run_with_daemon(fn)


def test_chat_model_error_is_logged():
    async def fn():
        msgs = [m async for m in client.stream(
            "chat", {"messages": [{"role": "user", "content": "hi"}]})]
        assert msgs[-1]["type"] == "error"
        log = await client.call("log", {"type": "error"})
        assert log["events"][0]["summary"] == "model is down"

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
        assert [e["type"] for e in got] == ["user_input", "model_call"]

    run_with_daemon(fn)
