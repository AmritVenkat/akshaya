"""The phone app link: real daemon and HTTP on 127.0.0.1, fake model, no Tailscale."""

import asyncio
import hashlib
import http.client
import json
import time

from amrit import client, config, remote
from amrit.daemon import Daemon
from amrit.keys import KeyStore
from amrit.robot.panel import ALLOWED
from tests.fakes import DictBackend
from tests.test_daemon import FakeModel


def run_link(fn, peer_ok=lambda ip: True, **model):
    async def main():
        config.ensure_home()
        cfg = config.load()
        cfg.remote_port = 0
        d = Daemon(cfg, clients={"ollama": FakeModel(**model)},
                   keys=KeyStore(config.db_path(), DictBackend()))
        d.remote.find_ip = lambda: "127.0.0.1"
        d.remote.peer_ok = peer_ok
        await d.start()
        try:
            await d.remote.refresh()
            return await fn(d)
        finally:
            await d.close()

    return asyncio.run(main())


def _request(port, verb, path, body=None, token=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = dict(headers or {})
    if token:
        h["Authorization"] = f"Bearer {token}"
    try:
        c.request(verb, path, body=json.dumps(body) if isinstance(body, dict) else body, headers=h)
        r = c.getresponse()
        return r.status, r.read()
    finally:
        c.close()


async def http_(d, *args, **kw):
    return await asyncio.to_thread(_request, d.remote.address[1], *args, **kw)


async def pair(d, device="Pixel 7"):
    code = (await client.call("app_pair_code"))["code"]
    status, body = await http_(d, "POST", "/v1/pair", {"code": code, "device": device})
    assert status == 200, body
    return json.loads(body)["token"]


async def call(d, token, method, params=None):
    status, body = await http_(d, "POST", "/v1/call",
                               {"method": method, "params": params or {}}, token)
    return status, [json.loads(line) for line in body.decode().splitlines()]


def test_pairing_stores_only_the_hash():
    async def fn(d):
        msg = await client.call("app_pair_code")
        assert msg["qr_text"].startswith(f"amrit://pair?h=127.0.0.1&p={msg['port']}&c={msg['code']}&n=")
        status, body = await http_(d, "POST", "/v1/pair",
                                   {"code": msg["code"].lower(), "device": "Pixel\x07 7"})
        reply = json.loads(body)
        assert status == 200 and reply["device_id"] == "d1" and reply["name"] == "Amrit"
        assert len(reply["token"]) == 43
        text = remote.devices_path().read_text(encoding="utf-8")
        assert reply["token"] not in text
        assert hashlib.sha256(reply["token"].encode()).hexdigest() in text
        # one use
        status, _ = await http_(d, "POST", "/v1/pair", {"code": msg["code"], "device": "x"})
        assert status == 401
        listed = (await client.call("app_devices"))["devices"]
        assert listed[0]["device"] == "Pixel 7" and "token_sha256" not in listed[0]
        log = json.dumps((await client.call("log", {"limit": 100}))["events"])
        assert reply["token"] not in log and msg["code"] not in log
        assert "1 paired device" in d.about_state()

    run_link(fn)


def test_wrong_code_five_times_cancels_it_and_expiry():
    async def fn(d):
        code = d.remote.new_code()["code"]
        for _ in range(5):
            assert d.remote._check_code("WRONG222") is False
        assert d.remote._check_code(code) is False
        code = d.remote.new_code()["code"]
        d.remote._code["expires"] = time.time() - 1
        status, body = await http_(d, "POST", "/v1/pair", {"code": code, "device": "x"})
        assert status == 401 and json.loads(body) == {"error": "bad code"}
        assert d.remote.devices.load() == []

    run_link(fn)


def test_at_most_five_devices():
    async def fn(d):
        for i in range(5):
            await pair(d, f"phone {i}")
        msg = await client.call("app_pair_code")
        assert msg["type"] == "error" and "revoke" in msg["message"]

    run_link(fn)


def test_token_needed_and_methods_listed():
    async def fn(d):
        status, lines = await call(d, None, "status")
        assert status == 401 and lines == [{"error": "unpaired"}]
        status, _ = await call(d, "not-a-token", "status")
        assert status == 401
        token = await pair(d)
        status, lines = await call(d, token, "status")
        assert status == 200 and lines[0]["type"] == "status"
        status, body = await http_(d, "GET", "/v1/methods", token=token)
        assert status == 200 and set(json.loads(body)["methods"]) == remote.REMOTE_ALLOWED
        assert d.remote.devices.load()[0]["last_seen"]
        events = (await client.call("log", {"limit": 100}))["events"]
        assert [e["summary"] for e in events if e["trigger"] == "app"][-2:] == [
            "phone app: status", "phone app: methods"]

    run_link(fn)


def test_every_allowed_method_exists_and_no_dangerous_one_is_allowed():
    for method in remote.REMOTE_ALLOWED:
        assert hasattr(Daemon, f"_m_{method}"), method
    everything = {n[3:] for n in dir(Daemon) if n.startswith("_m_")}
    for method in everything:
        if method.startswith(("vault", "google", "health", "profile", "files", "app_", "memory",
                              "project", "phone", "agent_hook", "shutdown", "access", "privacy",
                              "local")):
            assert method not in remote.REMOTE_ALLOWED, method
    assert not any("key" in m for m in remote.REMOTE_ALLOWED)
    assert not any(m.startswith("app_") for m in ALLOWED)


def test_method_not_allowed_and_bad_requests():
    async def fn(d):
        token = await pair(d)
        for method in ("vault_unlock", "vault_list", "shutdown", "app_pair_code", "app_revoke"):
            status, lines = await call(d, token, method)
            assert status == 403 and lines == [{"error": "method not allowed"}], method
        assert (await call(d, token, "decide", {"id": 1, "yes": "false"}))[0] == 400
        assert (await http_(d, "POST", "/v1/call", "nope", token))[0] == 400
        assert (await http_(d, "GET", "/v1/call", token=token))[0] == 405
        assert (await http_(d, "GET", "/", token=token))[0] == 404
        assert (await http_(d, "POST", "/v1/call", "x" * (remote.MAX_BODY + 1), token))[0] == 413
        assert (await http_(d, "POST", "/v1/call", None, token,
                            {"Transfer-Encoding": "chunked"}))[0] == 400

    run_link(fn)


def test_chat_streams_ndjson_as_app():
    async def fn(d):
        token = await pair(d)
        status, lines = await call(d, token, "chat",
                                   {"messages": [{"role": "user", "content": "hi"}]})
        assert status == 200
        assert [m["type"] for m in lines].count("chunk") == 2
        assert lines[-1]["type"] == "done" and lines[-1]["text"] == "hello there"
        log = await client.call("log", {"run": lines[-1]["run_id"]})
        assert {e["trigger"] for e in log["events"]} == {"app"}

    run_link(fn)


def test_morning_never_builds_and_decide_works():
    async def fn(d):
        token = await pair(d)

        async def boom(*a, **k):
            raise AssertionError("must not build")

        d.run_morning = boom
        _, lines = await call(d, token, "morning", {"force": True, "push": True})
        assert lines == [{"type": "morning", "data": None}]
        cid = d.approvals.add("task", "t", {"title": "t", "due": None, "notes": ""})
        _, lines = await call(d, token, "inbox")
        assert lines[0]["cards"][0]["id"] == cid and "nonce" not in lines[0]["cards"][0]
        _, lines = await call(d, token, "decide", {"id": cid, "yes": False})
        assert lines[0]["status"] == "rejected" and "nonce" not in lines[0]["card"]

    run_link(fn)


async def _open_watch(d, token):
    reader, writer = await asyncio.open_connection("127.0.0.1", d.remote.address[1])
    body = json.dumps({"method": "watch", "params": {"backlog": 1}}).encode()
    writer.write((f"POST /v1/call HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {token}\r\n"
                  f"Content-Length: {len(body)}\r\n\r\n").encode() + body)
    await writer.drain()
    head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
    assert b"200 OK" in head and b"chunked" in head
    await asyncio.wait_for(reader.readuntil(b'"event"'), 5)
    return reader, writer


def test_disconnect_mid_stream():
    async def fn(d):
        token = await pair(d)
        _, writer = await _open_watch(d, token)
        subscribers = len(d.log._subs)
        writer.close()
        for _ in range(100):
            if not d.remote._streams:
                break
            await asyncio.sleep(0.02)
        assert not d.remote._streams and len(d.log._subs) == subscribers - 1
        assert (await call(d, token, "status"))[0] == 200
        errors = (await client.call("log", {"type": "error"}))["events"]
        assert errors == []

    run_link(fn)


def test_revoke_and_local_only_cut_a_running_stream():
    async def fn(d):
        token = await pair(d)
        reader, writer = await _open_watch(d, token)
        assert (await client.call("app_revoke", {"id": "d1"}))["type"] == "ok"
        rest = await asyncio.wait_for(reader.read(), 5)   # the next event closes it
        assert not rest.endswith(b"0\r\n\r\n")
        writer.close()
        assert (await call(d, token, "status"))[0] == 401

        token = await pair(d)
        reader, writer = await _open_watch(d, token)
        await client.call("privacy", {"on": True})
        await asyncio.wait_for(reader.read(), 5)
        writer.close()
        status, lines = await call(d, token, "status")
        assert status == 503 and lines == [{"error": "local-only"}]
        status, _ = await http_(d, "POST", "/v1/pair", {"code": "x", "device": "y"})
        assert status == 503
        assert (await client.call("app_pair_code"))["type"] == "error"

    run_link(fn)


def test_ban_after_five_bad_tokens():
    async def fn(d):
        token = await pair(d)
        for _ in range(5):
            assert (await call(d, "bad", "status"))[0] == 401
        assert (await call(d, token, "status"))[0] == 429   # even the good token
        d.remote._banned["127.0.0.1"] = time.monotonic() - 1
        assert (await call(d, token, "status"))[0] == 200

    run_link(fn)


def test_peer_outside_tailnet_is_refused():
    async def fn(d):
        reader, writer = await asyncio.open_connection("127.0.0.1", d.remote.address[1])
        writer.write(b"GET /v1/methods HTTP/1.1\r\n\r\n")
        try:
            assert await asyncio.wait_for(reader.read(), 5) == b""
        except ConnectionError:
            pass
        writer.close()

    run_link(fn, peer_ok=remote.in_tailnet)
    assert remote.in_tailnet("100.64.0.1") and remote.in_tailnet("100.127.255.254")
    assert not any(map(remote.in_tailnet, ["100.128.0.1", "192.168.1.2", "127.0.0.1", "", "x"]))


def test_off_without_tailscale_logs_once_and_follows_it():
    async def fn(d):
        ips = [None]
        d.remote.find_ip = lambda: ips[0]
        await d.remote.refresh()
        await d.remote.refresh()
        assert d.remote.address is None and "off (Tailscale not running)" in d.about_state()
        msg = await client.call("app_pair_code")
        assert msg["type"] == "error" and "Tailscale" in msg["message"]
        off = [e for e in d.log.query(limit=100) if "link off" in e["summary"]]
        assert [e["summary"] for e in off] == ["phone app link off: Tailscale not running"]
        ips[0] = "127.0.0.1"
        assert (await client.call("app_pair_code"))["type"] == "app_code"

    run_link(fn)


def test_config_section_and_cli_offline(capsys):
    from amrit.cli import main

    config.ensure_home()
    assert config.load().remote_port == 8765 and config.load().remote_enabled
    store = remote.DeviceStore(lambda p: None)
    store.add("Pixel [bold]")
    assert main(["phone", "devices"]) == 0
    assert "Pixel [bold]" in capsys.readouterr().out
    assert main(["phone", "revoke", "d1"]) == 0 and store.load() == []
    assert main(["phone", "revoke", "d9"]) == 1


def test_link_stopping_does_not_cut_a_running_action():
    async def fn(d):
        token = await pair(d)
        started, finish, done = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def slow(card_id, yes, by, dry_run=False):
            started.set()
            await finish.wait()
            done.set()
            return {"card": {}, "status": "done"}

        d.decide = slow
        request = asyncio.create_task(call(d, token, "decide", {"id": 1, "yes": True}))
        await asyncio.wait_for(started.wait(), 5)
        await d.remote.close()
        finish.set()
        await asyncio.wait_for(done.wait(), 5)
        await asyncio.gather(request, return_exceptions=True)

    run_link(fn)
