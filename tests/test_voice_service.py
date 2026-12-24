"""Daemon push-to-talk. The mic, Whisper and the Windows voice are always faked."""

import asyncio
import re
import threading
import tomllib
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from amrit import client, config, voice_service
from amrit.daemon import Daemon
from amrit.keys import KeyStore
from amrit.remote import REMOTE_ALLOWED
from amrit.voice import SAMPLE_RATE
from amrit.voice_service import speakable
from tests.fakes import DictBackend
from tests.test_daemon import FakeModel

ANSWER = ["**Hello** there, see [the docs](https://example.com/x).\n",
          "```py\nprint(1)\n```\n"]


class Mic:
    """Feeds `seconds` of silence-like audio as soon as it is opened."""

    def __init__(self):
        self.seconds, self.opened, self.closed, self.error = 1.0, 0, 0, None

    def __call__(self, callback):
        if self.error:
            raise self.error
        self.opened += 1
        left = int(self.seconds * SAMPLE_RATE)
        while left > 0:
            n = min(1600, left)
            callback(np.zeros((n, 1), dtype="float32"), n, None, None)
            left -= n
        return SimpleNamespace(stop=lambda: None, close=self._close)

    def _close(self):
        self.closed += 1


class Whisper:
    def __init__(self):
        self.text, self.loads, self.downloads, self.samples = "um what is the the plan", 0, [], []
        self.gate = None
        self.running = threading.Event()

    def load(self, model, allow_download):
        self.loads += 1
        self.downloads.append((model, allow_download))
        return self

    def transcribe(self, audio, **kw):
        assert kw == {"language": "en", "vad_filter": True, "beam_size": 1}
        self.samples.append(len(audio))
        self.running.set()
        if self.gate:
            assert self.gate.wait(5)
        return [SimpleNamespace(text=self.text)], None


class Speaker:
    def __init__(self):
        self.said, self.stops, self.made = [], 0, []

    def make(self, rate, voice_name, on_error):
        self.made.append((rate, voice_name))
        return self

    def speak(self, text):
        self.said.append(text)

    def stop(self):
        self.stops += 1

    def close(self):
        pass


class Model(FakeModel):
    def __init__(self):
        super().__init__()
        self.seen = []

    async def stream(self, messages):
        self.seen.append([dict(m) for m in messages])
        for piece in ANSWER:
            yield piece
        self._stats = voice_service_stats()


def voice_service_stats():
    from amrit.llm import CallStats

    return CallStats("fake", "echo", prompt_tokens=5, output_tokens=2, duration_s=0.01)


@pytest.fixture
def fakes(monkeypatch):
    f = SimpleNamespace(mic=Mic(), whisper=Whisper(), speaker=Speaker(), model=Model(),
                        now=1000.0)
    monkeypatch.setattr(voice_service, "open_mic", f.mic)
    monkeypatch.setattr(voice_service, "load_whisper", f.whisper.load)
    monkeypatch.setattr(voice_service, "make_speaker", f.speaker.make)
    return f


def run(fakes, fn, **cfg_changes):
    async def main():
        config.ensure_home()
        cfg = config.load()
        for k, v in cfg_changes.items():
            setattr(cfg, k, v)
        d = Daemon(cfg, clients={"ollama": fakes.model},
                   keys=KeyStore(config.db_path(), DictBackend()))
        d.voice.clock = lambda: fakes.now
        await d.start()
        try:
            return await fn(d)
        finally:
            await d.close()

    return asyncio.run(main())


async def ask(method):
    return [m async for m in client.stream(method)]


def shape(msgs):
    return [f"{m['type']}:{m['state']}" if m["type"] == "voice" else m["type"] for m in msgs]


async def turn():
    assert await ask("voice_start") == [{"type": "voice", "state": "listening"}]
    return await ask("voice_stop")


def test_happy_path_streams_transcript_chat_and_speaks(fakes):
    async def fn(d):
        msgs = await turn()
        kinds = shape(msgs)
        assert kinds[:4] == ["voice:thinking", "voice:loading", "voice:thinking", "transcript"]
        assert "chunk" in kinds and kinds[-1] == "done"
        assert msgs[3]["text"] == "What is the plan."
        heard = [m["event"] for m in msgs if m["type"] == "event"
                 and m["event"]["type"] == "user_input"]
        assert heard[0]["trigger"] == "voice" and "What is the plan." in heard[0]["summary"]
        assert fakes.speaker.said == ["Hello there, see the docs. code omitted."]
        assert fakes.speaker.made == [(1, "")]
        assert fakes.whisper.downloads == [("base.en", True)]
        assert fakes.whisper.samples == [SAMPLE_RATE]
        assert fakes.mic.closed == 1
        assert not list(config.home().rglob("*.wav"))

    run(fakes, fn)


def test_follow_up_shares_the_conversation_for_ten_minutes(fakes):
    def turns_sent():
        return [m["role"] for m in fakes.model.seen[-1] if m["role"] != "system"]

    async def fn(d):
        await turn()
        fakes.now += 599
        second = await turn()
        assert "voice:loading" not in shape(second)
        assert turns_sent() == ["user", "assistant", "user"]
        fakes.now += 601
        await turn()
        assert turns_sent() == ["user"]

    run(fakes, fn)


def test_speak_off_and_local_only_never_downloads(fakes):
    async def fn(d):
        d.router.set_privacy(True)
        assert shape(await turn())[-1] == "done"
        assert fakes.speaker.said == [] and fakes.speaker.made == []
        assert fakes.whisper.downloads == [("base.en", False)]

    run(fakes, fn, voice_speak=False)


@pytest.mark.parametrize("seconds,text", [(0.2, "hello"), (1.0, ""), (1.0, "um uh")])
def test_short_or_empty_clip_does_not_chat(fakes, seconds, text):
    fakes.mic.seconds, fakes.whisper.text = seconds, text

    async def fn(d):
        msgs = await turn()
        assert msgs[-2:] == [{"type": "transcript", "text": ""},
                             {"type": "voice", "state": "idle"}]
        assert not fakes.model.seen
        if seconds < 0.35:
            assert fakes.whisper.loads == 0

    run(fakes, fn)


def test_errors(fakes):
    async def fn(d):
        assert (await ask("voice_stop"))[0] == {"type": "error", "message": "Not listening"}
        await ask("voice_start")
        assert (await ask("voice_start"))[0]["message"] == "Already listening"
        assert fakes.mic.opened == 1
        await ask("voice_cancel")
        fakes.mic.error = RuntimeError("PortAudio: no default input")
        assert await ask("voice_start") == [{"type": "error",
                                             "message": "No microphone found"}]
        fakes.mic.error = None
        assert shape(await turn())[-1] == "done"     # recovered

    run(fakes, fn)


def test_disabled(fakes):
    async def fn(d):
        assert "enabled = false" in (await ask("voice_start"))[0]["message"]
        assert fakes.mic.opened == 0
        assert "Voice: off" in d.about_state()

    run(fakes, fn, voice_enabled=False)


def test_speech_to_text_failure_is_reported(fakes, monkeypatch):
    def broken(model, allow_download):
        raise voice_service.VoiceError("The speech model isn't downloaded yet.")

    monkeypatch.setattr(voice_service, "load_whisper", broken)

    async def fn(d):
        msgs = await turn()
        assert msgs[-1] == {"type": "error", "message": "The speech model isn't downloaded yet."}
        assert not fakes.model.seen

    run(fakes, fn)


def test_recording_stops_itself_but_is_kept(fakes):
    fakes.mic.seconds = 3

    async def fn(d):
        d.voice.max_seconds = 0.5
        await ask("voice_start")
        await asyncio.sleep(0.8)
        assert fakes.mic.closed == 1 and not d.voice.listening
        assert shape(await ask("voice_stop"))[-1] == "done"
        assert fakes.whisper.samples == [SAMPLE_RATE // 2]      # capped

    run(fakes, fn)


def test_cancel_discards_audio_and_stops_speech(fakes):
    async def fn(d):
        await turn()
        stops = fakes.speaker.stops
        assert await ask("voice_cancel") == [{"type": "voice", "state": "idle"}]
        assert fakes.speaker.stops == stops + 1
        await ask("voice_start")
        assert fakes.speaker.stops == stops + 2      # a new recording hushes too
        await ask("voice_cancel")
        assert (await ask("voice_stop"))[0]["message"] == "Not listening"
        assert len(fakes.whisper.samples) == 1 and fakes.mic.closed == 2

    run(fakes, fn)


def test_cancel_while_transcribing_drops_the_turn(fakes):
    fakes.whisper.gate = threading.Event()

    async def fn(d):
        await ask("voice_start")
        stopping = asyncio.create_task(ask("voice_stop"))
        assert await asyncio.to_thread(fakes.whisper.running.wait, 5)
        await ask("voice_cancel")
        fakes.whisper.gate.set()
        msgs = await stopping
        assert msgs[-1] == {"type": "voice", "state": "idle"}
        assert "transcript" not in shape(msgs)
        assert not fakes.model.seen and not fakes.speaker.said

    run(fakes, fn)


def test_model_loads_once_and_unloads_when_idle(fakes):
    async def fn(d):
        assert fakes.whisper.loads == 0 and not d.voice.unload_if_idle()     # lazy
        await turn()
        fakes.now += 599
        assert not d.voice.unload_if_idle()
        await turn()
        assert fakes.whisper.loads == 1
        fakes.now += 600
        assert d.voice.unload_if_idle()
        assert "voice:loading" in shape(await turn())
        assert fakes.whisper.loads == 2

    run(fakes, fn)


def test_unload_minutes_zero_frees_after_each_use(fakes):
    async def fn(d):
        await turn()
        await turn()
        assert fakes.whisper.loads == 2

    run(fakes, fn, voice_unload_minutes=0)


def test_voice_config_and_about(fakes):
    async def fn(d):
        assert await client.call("voice_config") == {
            "type": "voice_config", "enabled": True, "hotkey": "right_ctrl", "speak": True}
        assert ("Voice: hold Right Ctrl to talk (Whisper base.en on this laptop; "
                "spoken answers on)") in d.about_state()

    run(fakes, fn)


def test_voice_is_local_protocol_only():
    methods = {"voice_start", "voice_stop", "voice_cancel", "voice_config"}
    assert all(hasattr(Daemon, f"_m_{m}") for m in methods)
    assert not methods & REMOTE_ALLOWED
    for path in ("amrit/robot/panel.py", "amrit/robot/ui/tauri-bridge.js"):
        src = (Path(__file__).parents[1] / path).read_text(encoding="utf-8")
        assert not re.search(r"voice_(start|stop|cancel|config)", src)


def test_config_section_is_appended_to_an_old_config():
    config.home().mkdir(parents=True)
    config.config_path().write_text('[models]\nlocal = "x"\n', encoding="utf-8")
    cfg = config.load()
    voice = tomllib.loads(config.config_path().read_text(encoding="utf-8"))["voice"]
    assert {k: voice[k] for k in ("enabled", "hotkey", "model", "speak", "rate", "voice_name",
                                  "unload_minutes")} == {
        "enabled": True, "hotkey": "right_ctrl", "model": "base.en", "speak": True, "rate": 1,
        "voice_name": "", "unload_minutes": 10}
    assert cfg.voice_hotkey == "right_ctrl"


@pytest.mark.parametrize("md,plain", [
    ("# Title\n\n- one\n- **two**", "Title. one. two."),
    ("Run `amrit voice` now.", "Run amrit voice now."),
    ("Before\n```\nrm x\n```\nAfter", "Before. code omitted. After."),
    ("Cut off\n```py\nx = 1", "Cut off. code omitted."),
    ("Scores:\n| a | b |\n|---|---|\n| 1 | 2 |\n", "Scores: see the screen."),
    ("[Devpost](https://devpost.com/a_(b)) and https://x.io/y", "Devpost and a link"),
    ("> *quoted* my_file_name __bold__\n\n---\n", "quoted my_file_name bold."),
    ("", ""),
])
def test_speakable(md, plain):
    assert speakable(md).rstrip(".") == plain.rstrip(".")


def test_speakable_is_cut_short():
    out = speakable("This is a sentence. " * 100)
    assert out.endswith("sentence. …the rest is on screen") and len(out) < 630
    assert speakable("word " * 300).endswith("word …the rest is on screen")


def test_load_whisper_stays_offline_when_not_allowed(monkeypatch):
    import sys

    calls = []

    def model(name, **kw):
        calls.append(kw.get("local_files_only", False))
        if kw.get("local_files_only"):
            raise OSError("not cached")
        return "model"

    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=model))
    with pytest.raises(voice_service.VoiceError):
        REAL_LOAD("base.en", False)
    assert calls == [True]
    assert REAL_LOAD("base.en", True) == "model" and calls == [True, True, False]


REAL_LOAD = voice_service.load_whisper     # taken at import, before the guard replaces it
