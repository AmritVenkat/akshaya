"""Push-to-talk voice, owned by the daemon.

The desktop robot detects the hotkey and calls voice_start / voice_stop / voice_cancel over
the local protocol. Everything here happens on this laptop:

  * audio is recorded into memory only: never written to disk, logged or uploaded
  * faster-whisper turns it into text (CPU, int8). The model downloads once (never in
    local-only mode), is loaded on first use and unloaded after [voice] unload_minutes
  * the answer is read out by the built-in Windows voice (SAPI)

The microphone, the model and the voice are reached through `open_mic`, `load_whisper` and
`make_speaker`, so tests can fake all three.
"""

from __future__ import annotations

import asyncio
import gc
import queue
import re
import threading
import time
from typing import Callable

from amrit.voice import MAX_SECONDS, MIN_SECONDS, SAMPLE_RATE, cleanup

CONVERSATION_S = 600      # follow-ups within this long share one conversation
MAX_HISTORY = 12
MAX_SPOKEN = 600
UNLOAD_CHECK_S = 30
NO_MIC = "No microphone found"
NEED_EXTRAS = 'Voice needs extra packages: pip install -e ".[voice]"'

# SAPI SpeechVoiceSpeakFlags
_ASYNC, _PURGE, _NOT_XML = 1, 2, 16


class VoiceError(Exception):
    """A message that is safe and useful to show the user."""


# ---- the real hardware and model (faked in tests) ------------------------------

def open_mic(callback):
    """A started 16 kHz mono float32 input stream on the default microphone."""
    import sounddevice as sd

    stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32",
                            callback=callback)
    try:
        stream.start()
    except Exception:
        stream.close()
        raise
    return stream


def load_whisper(model: str, allow_download: bool):
    """The downloaded copy if there is one (no network at all), else download it once."""
    from faster_whisper import WhisperModel

    kw = {"device": "cpu", "compute_type": "int8"}
    try:
        return WhisperModel(model, local_files_only=True, **kw)
    except Exception:
        if not allow_download:
            raise VoiceError("The speech model isn't downloaded yet. Turn local-only mode off "
                             "once (amrit privacy off) and try again.")
    return WhisperModel(model, **kw)


def transcribe(model, audio) -> str:
    segments, _ = model.transcribe(audio, language="en", vad_filter=True, beam_size=1)
    return " ".join(s.text.strip() for s in segments).strip()


def _sapi(rate: int, voice_name: str):
    """A SpVoice on the calling thread (COM must be initialized there)."""
    import comtypes.client

    voice = comtypes.client.CreateObject("SAPI.SpVoice")
    voice.Rate = max(-10, min(10, int(rate)))
    want = voice_name.strip().lower()
    if want:
        tokens = voice.GetVoices()
        for i in range(tokens.Count):
            token = tokens.Item(i)
            if want in token.GetDescription().lower():
                voice.Voice = token
                break
    return voice


def list_voices() -> list[str]:
    import comtypes

    comtypes.CoInitialize()
    tokens = _sapi(0, "").GetVoices()
    return [tokens.Item(i).GetDescription() for i in range(tokens.Count)]


def say_now(text: str, rate: int, voice_name: str) -> None:
    """Speak and wait until it is finished (CLI)."""
    import comtypes

    comtypes.CoInitialize()
    _sapi(rate, voice_name).Speak(text, _NOT_XML)


class SapiSpeaker:
    """The Windows voice on its own thread. speak() and stop() return at once."""

    def __init__(self, rate: int, voice_name: str, on_error: Callable[[Exception], None]):
        self._q: queue.Queue = queue.Queue()
        self._args = (rate, voice_name)
        self._on_error = on_error
        self._thread = threading.Thread(target=self._run, name="amrit-tts", daemon=True)
        self._thread.start()

    def speak(self, text: str) -> None:
        self._q.put(text)

    def stop(self) -> None:
        self._q.put("")     # an empty purge cuts off whatever is being said

    def close(self) -> None:
        self.stop()
        self._q.put(None)
        self._thread.join(2)

    def _run(self) -> None:
        try:
            import comtypes

            comtypes.CoInitialize()
            voice = _sapi(*self._args)
        except Exception as e:
            self._on_error(e)
            return
        while (text := self._q.get()) is not None:
            try:
                voice.Speak(text, _ASYNC | _PURGE | _NOT_XML)
            except Exception as e:
                self._on_error(e)


def make_speaker(rate: int, voice_name: str, on_error: Callable[[Exception], None]):
    return SapiSpeaker(rate, voice_name, on_error)


# ---- what gets read out ---------------------------------------------------------

_FENCE = re.compile(r"(```|~~~).*?(\1|\Z)", re.S)
_TABLE = re.compile(r"(?:^[ \t]*\|.*(?:\n|\Z))+", re.M)
_LINK = re.compile(r"!?\[([^\]]*)\]\((?:[^()]|\([^()]*\))*\)")
_URL = re.compile(r"<?\bhttps?://[^\s>)\]]+>?")
_LINE_START = re.compile(r"^[ \t]*(?:#{1,6}[ \t]+|>[ \t]?|[-*+•][ \t]+(?:\[[ xX]\][ \t]+)?)", re.M)
_RULE = re.compile(r"^[ \t]*([-*_=])(?:[ \t]*\1){2,}[ \t]*$", re.M)
_EMPHASIS = re.compile(r"\*+|~~|`|(?<!\w)_+|_+(?!\w)")


def speakable(text: str, limit: int = MAX_SPOKEN) -> str:
    """Markdown answer -> plain sentences for the voice."""
    t = _FENCE.sub("\ncode omitted.\n", text.replace("\r\n", "\n"))
    t = _TABLE.sub("see the screen.\n", t)
    t = _LINK.sub(r"\1", t)
    t = _URL.sub("a link", t)
    t = _RULE.sub("", t)
    t = _LINE_START.sub("", t)
    t = _EMPHASIS.sub("", t)
    lines = [ln.strip() for ln in t.split("\n") if ln.strip()]
    t = " ".join(ln if ln[-1] in ".!?:;," else ln + "." for ln in lines)
    t = re.sub(r"\s{2,}", " ", t).strip()
    if len(t) <= limit:
        return t
    head = t[:limit]
    end = max(head.rfind(m) for m in (". ", "! ", "? "))
    cut = head[:end + 1] if end >= limit // 2 else head.rsplit(" ", 1)[0]
    return cut.rstrip() + " …the rest is on screen"


def key_label(hotkey: str) -> str:
    """'right_ctrl' -> 'Right Ctrl'"""
    return hotkey.replace("_", " ").title()


# ---- the service ----------------------------------------------------------------

class VoiceService:
    def __init__(self, cfg, chat, privacy: Callable[[], bool],
                 log_error: Callable[[str], None], clock: Callable[[], float] = time.monotonic):
        self.cfg = cfg
        self._chat = chat              # the daemon's `chat` method
        self._privacy = privacy
        self._log_error = log_error
        self.clock = clock
        self.max_seconds: float = MAX_SECONDS
        self._lock = asyncio.Lock()    # start / stop of the microphone, one at a time
        self._stream = None
        self._chunks: list | None = None     # not None = a recording waits for voice_stop
        self._limit: asyncio.TimerHandle | None = None
        self._gen = 0                  # bumped by start and cancel: older turns go quiet
        self._model = None
        self._model_lock = threading.Lock()
        self._used = 0.0
        self._speaker = None
        self._history: list[dict] = []
        self._history_at = 0.0

    # ---- recording -------------------------------------------------------

    @property
    def listening(self) -> bool:
        return self._stream is not None

    async def start(self, send) -> None:
        async with self._lock:
            if not self.cfg.voice_enabled:
                await send({"type": "error", "message": "Voice is off ([voice] enabled = false)"})
                return
            if self.listening:
                await send({"type": "error", "message": "Already listening"})
                return
            self._gen += 1
            self._hush()
            chunks: list = []
            left = [int(self.max_seconds * SAMPLE_RATE)]

            def callback(indata, frames, t, status) -> None:   # the audio thread
                if left[0] > 0:
                    block = indata[:left[0], 0].copy()
                    left[0] -= len(block)
                    chunks.append(block)

            try:
                self._stream = await asyncio.to_thread(open_mic, callback)
            except ImportError:
                await send({"type": "error", "message": NEED_EXTRAS})
                return
            except Exception as e:
                self._log_error(f"voice: microphone: {type(e).__name__}")
                await send({"type": "error", "message": NO_MIC})
                return
            self._chunks = chunks
            self._limit = asyncio.get_running_loop().call_later(self.max_seconds,
                                                                self._close_mic)
        await send({"type": "voice", "state": "listening"})

    def _close_mic(self) -> None:
        """Release the microphone. What was recorded stays until stop or cancel."""
        if self._limit:
            self._limit.cancel()
            self._limit = None
        stream, self._stream = self._stream, None
        if stream is None:
            return
        try:
            stream.stop()
            stream.close()
        except Exception as e:   # e.g. the mic was unplugged
            self._log_error(f"voice: microphone: {type(e).__name__}")

    # ---- the turn ---------------------------------------------------------

    async def stop(self, send) -> None:
        async with self._lock:
            chunks, self._chunks = self._chunks, None
            self._close_mic()
            gen = self._gen
        if chunks is None:
            await send({"type": "error", "message": "Not listening"})
            return
        await send({"type": "voice", "state": "thinking"})
        text = ""
        if sum(len(c) for c in chunks) >= SAMPLE_RATE * MIN_SECONDS:
            try:
                if self._model is None:
                    await send({"type": "voice", "state": "loading"})
                    await asyncio.to_thread(self._load)
                    await send({"type": "voice", "state": "thinking"})
                text = cleanup(await asyncio.to_thread(self._transcribe, chunks))
            except Exception as e:
                message = (str(e) if isinstance(e, VoiceError) else NEED_EXTRAS
                           if isinstance(e, ImportError) else
                           f"Speech to text failed: {type(e).__name__}")
                self._log_error(f"voice: speech to text: {type(e).__name__}: {str(e)[:120]}")
                await send({"type": "error", "message": message})
                return
        del chunks
        if gen != self._gen:    # cancelled, or a new recording began: drop this one
            await send({"type": "voice", "state": "idle"})
            return
        await send({"type": "transcript", "text": text})
        if not text:
            await send({"type": "voice", "state": "idle"})
            return
        await self._answer(text, gen, send)

    async def _answer(self, text: str, gen: int, send) -> None:
        if self.clock() - self._history_at > CONVERSATION_S:
            self._history = []
        messages = self._history[-MAX_HISTORY:] + [{"role": "user", "content": text}]
        self._history_at = self.clock()
        done: dict = {}

        async def watched(msg: dict) -> None:
            if msg.get("type") == "done":
                done.update(msg)
                # remembered before it goes out, so an immediate follow-up has it
                self._history = messages + [{"role": "assistant", "content": msg.get("text", "")}]
                self._history_at = self.clock()
            await send(msg)

        await self._chat({"messages": messages, "trigger": "voice"}, watched, None)
        if done and self.cfg.voice_speak and gen == self._gen:
            self._speak(done.get("text") or "")

    async def cancel(self) -> None:
        self._gen += 1        # first: a turn in flight must not speak
        async with self._lock:
            self._chunks = None
            self._close_mic()
        self._hush()

    # ---- the model --------------------------------------------------------

    def _load(self):
        with self._model_lock:
            if self._model is None:
                self._model = load_whisper(self.cfg.whisper_model, not self._privacy())
            self._used = self.clock()
            return self._model

    def _transcribe(self, chunks: list) -> str:
        import numpy as np

        audio = np.concatenate(chunks)
        model = self._load()
        with self._model_lock:
            try:
                return transcribe(model, audio)
            finally:
                self._used = self.clock()
                if self.cfg.voice_unload_minutes <= 0:
                    self._model = None

    def unload_if_idle(self) -> bool:
        if not self._model_lock.acquire(blocking=False):
            return False      # busy right now
        try:
            if (self._model is None
                    or self.clock() - self._used < self.cfg.voice_unload_minutes * 60):
                return False
            self._model = None
        finally:
            self._model_lock.release()
        gc.collect()
        return True

    async def unload_loop(self) -> None:
        while True:
            await asyncio.sleep(UNLOAD_CHECK_S)
            self.unload_if_idle()

    # ---- speaking -----------------------------------------------------------

    def _speak(self, answer: str) -> None:
        spoken = speakable(answer)
        if not spoken:
            return
        try:
            if self._speaker is None:
                self._speaker = make_speaker(self.cfg.voice_rate, self.cfg.voice_name,
                                             self._speaker_failed)
            self._speaker.speak(spoken)
        except Exception as e:
            self._speaker_failed(e)

    def _speaker_failed(self, e: Exception) -> None:
        self._log_error(f"voice: speaking: {type(e).__name__}")

    def _hush(self) -> None:
        if self._speaker is not None:
            self._speaker.stop()

    def close(self) -> None:
        self._gen += 1
        self._chunks = None
        self._close_mic()
        if self._speaker is not None:
            self._speaker.close()
            self._speaker = None
        self._model = None
