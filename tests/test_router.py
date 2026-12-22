import asyncio

import pytest

from akshaya import config
from akshaya.events import EventLog
from akshaya.keys import KeyStore
from akshaya.llm import ModelError
from akshaya.router import Router
from tests.fakes import DictBackend, FakeLocal, ScriptedCloud

MSGS = [{"role": "user", "content": "hi"}]


def setup(groq_behaviour=None, gemini_behaviour=None, groq_keys=("g1", "g2"), gemini_keys=("m1",)):
    config.ensure_home()
    cfg = config.load()
    log = EventLog(config.db_path(), config.logs_dir())
    ks = KeyStore(config.db_path(), DictBackend())
    for label in groq_keys:
        ks.add("groq", label, f"secret-{label}")
    for label in gemini_keys:
        ks.add("gemini", label, f"secret-{label}")
    clients = {
        "groq": ScriptedCloud("groq", groq_behaviour or {}, "groq answer"),
        "gemini": ScriptedCloud("gemini", gemini_behaviour or {}, "gemini answer"),
        "ollama": FakeLocal(),
    }
    return Router(cfg, log, ks, clients), clients, ks


def run(router, task="chat", msgs=MSGS):
    events = []

    async def emit(type, summary, **kw):
        events.append((type, summary))

    async def go():
        return "".join([p async for p in router.stream(task, msgs, emit)])

    return asyncio.run(go()), events


def test_uses_first_route():
    r, c, _ = setup()
    text, events = run(r)
    assert text == "groq answer"
    assert r.last_stats.provider == "groq"
    assert events[0][0] == "plan"


def test_rate_limited_key_rotates_and_cools_down():
    r, c, ks = setup(groq_behaviour={"secret-g1": "429"})
    text, events = run(r)
    assert text == "groq answer"
    assert r.last_key_label == "g2"
    assert any("rate-limited" in s for _, s in events)
    g1 = [k for k in ks.list("groq") if k.label == "g1"][0]
    assert not g1.available


def test_bad_key_disabled():
    r, c, ks = setup(groq_behaviour={"secret-g1": "401"})
    run(r)
    g1 = [k for k in ks.list("groq") if k.label == "g1"][0]
    assert g1.disabled


def test_all_groq_limited_falls_back_to_gemini():
    r, c, _ = setup(groq_behaviour={"secret-g1": "429", "secret-g2": "429"})
    text, _ = run(r)
    assert text == "gemini answer"


def test_server_error_skips_to_next_route():
    r, c, _ = setup(groq_behaviour={"secret-g1": "500", "secret-g2": "500"})
    text, _ = run(r)
    assert text == "gemini answer"
    assert len(c["groq"].calls) == 1  # provider problem: don't burn every key


def test_no_keys_falls_back_to_local():
    r, c, _ = setup(groq_keys=(), gemini_keys=())
    text, _ = run(r)
    assert text == "local answer"
    assert r.last_key_label == "local"


def test_privacy_forces_local():
    r, c, _ = setup()
    r.set_privacy(True)
    text, events = run(r)
    assert text == "local answer"
    assert c["groq"].calls == []
    assert "privacy" in events[0][1]


def test_long_messages_route_to_gemini():
    r, c, _ = setup()
    big = [{"role": "user", "content": "x" * 40000}]
    text, events = run(r, msgs=big)
    assert text == "gemini answer"
    assert "task=long" in events[0][1]


def test_budget_exhausted_skips_provider():
    r, c, _ = setup()
    r.cfg.budgets["groq"] = 100
    r.log.emit("model_call", "x", provider="groq", key_label="g1", prompt_tokens=90,
               output_tokens=20)
    text, events = run(r)
    assert text == "gemini answer"
    assert any("budget" in s for _, s in events)


def test_nothing_available_raises():
    r, c, _ = setup(groq_keys=(), gemini_keys=())

    class DeadLocal(FakeLocal):
        async def stream(self, messages):
            raise ModelError("ollama down")
            yield  # pragma: no cover

    r.clients["ollama"] = DeadLocal()
    with pytest.raises(ModelError):
        run(r)


def test_keystore_never_stores_secret_in_sqlite():
    config.ensure_home()
    ks = KeyStore(config.db_path(), DictBackend())
    ks.add("groq", "k", "gsk_supersecretvalue1234567890")
    raw = config.db_path().read_bytes()
    assert b"supersecret" not in raw
    assert ks.secret("groq", "k") == "gsk_supersecretvalue1234567890"



def test_local_model_off_never_calls_ollama():
    import pytest

    from akshaya.llm import ModelError
    from akshaya.router import LocalOff

    r, c, _ = setup(groq_behaviour={"secret-g1": "500", "secret-g2": "500"}, gemini_keys=())
    r.set_local(False)
    assert r.local_on is False and r.privacy is False
    task, routes = r.plan("chat", MSGS)
    assert "ollama" not in routes
    with pytest.raises(LocalOff):
        run(r, "private")
    with pytest.raises(ModelError) as e:     # cloud failed and local is off: say so, don't use it
        run(r, "chat")
    assert "local model is off" in str(e.value)
    assert c["ollama"].calls == 0
    # local-only mode turns the local model back on
    r.set_privacy(True)
    assert r.local_on and r.plan("chat", MSGS)[1] == ["ollama"]
    r.log.close()
