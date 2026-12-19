"""Push-to-talk voice. Hold a hotkey, speak, release.

  * audio is recorded into memory only: never written to disk, never uploaded
  * faster-whisper turns it into text on this laptop (the model downloads once, ~150 MB
    for base.en, on first use)
  * a cleanup step removes filler words
  * ask hotkey -> the text goes to Akshaya; dictate hotkey -> it is typed into the focused app

Install with: pip install -e ".[voice]"
"""

from __future__ import annotations

import re
import threading
import time
from typing import Callable

SAMPLE_RATE = 16000
MAX_SECONDS = 60
MIN_SECONDS = 0.35

_FILLERS = re.compile(r"\b(u+m+|u+h+|e+r+m+|h+m+|you know|i mean|sort of|kind of)\b[,.]?\s*", re.I)
_REPEAT = re.compile(r"\b(\w+)(\s+\1\b)+", re.I)


def cleanup(text: str) -> str:
    """'um so uh remind me to to call mom' -> 'So remind me to call mom.'"""
    t = _FILLERS.sub("", text)
    t = _REPEAT.sub(r"\1", t)
    t = re.sub(r"\s+([,.!?])", r"\1", t)
    t = re.sub(r"\s{2,}", " ", t).strip(" ,")
    if not t:
        return ""
    t = t[0].upper() + t[1:]
    if t[-1] not in ".!?":
        t += "."
    return t


class Voice:
    """States reported through on_state: listening, transcribing, idle, error:<msg>, loading."""

    def __init__(self, model: str, device: str, ask_hotkey: str, dictate_hotkey: str,
                 on_state: Callable[[str], None], on_ask: Callable[[str], None]):
        self.model_name, self.device = model, device
        self.ask_hotkey, self.dictate_hotkey = ask_hotkey, dictate_hotkey
        self.on_state, self.on_ask = on_state, on_ask
        self._model = None
        self._model_lock = threading.Lock()
        self._busy = threading.Lock()
        self._hooks: list = []

    # ---- hotkeys ---------------------------------------------------------

    def start(self) -> None:
        import keyboard

        self._hooks.append(keyboard.add_hotkey(self.ask_hotkey, lambda: self._trigger("ask")))
        self._hooks.append(keyboard.add_hotkey(self.dictate_hotkey,
                                               lambda: self._trigger("dictate")))
        threading.Thread(target=self._warm, daemon=True).start()

    def stop(self) -> None:
        import keyboard

        for h in self._hooks:
            try:
                keyboard.remove_hotkey(h)
            except (KeyError, ValueError):
                pass
        self._hooks.clear()

    def _trigger(self, mode: str) -> None:
        if not self._busy.acquire(blocking=False):
            return  # already listening
        hotkey = self.ask_hotkey if mode == "ask" else self.dictate_hotkey
        threading.Thread(target=self._session, args=(mode, hotkey), daemon=True).start()

    # ---- pipeline --------------------------------------------------------

    def _warm(self) -> None:
        try:
            self._load()
        except Exception as e:
            self.on_state(f"error:speech model failed to load: {e}")

    def _load(self):
        with self._model_lock:
            if self._model is None:
                self.on_state("loading")
                from faster_whisper import WhisperModel

                compute = "int8" if self.device == "cpu" else "float16"
                self._model = WhisperModel(self.model_name, device=self.device,
                                           compute_type=compute)
                self.on_state("idle")
        return self._model

    def _record(self, hotkey: str) -> "np.ndarray":
        import keyboard
        import numpy as np
        import sounddevice as sd

        held_key = hotkey.split("+")[-1].strip()
        chunks: list = []

        def cb(indata, frames, t, status):
            chunks.append(indata.copy())

        started = time.time()
        with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", callback=cb):
            while keyboard.is_pressed(held_key) and time.time() - started < MAX_SECONDS:
                time.sleep(0.02)
        return np.concatenate(chunks)[:, 0] if chunks else np.zeros(0, dtype="float32")

    def transcribe(self, audio) -> str:
        model = self._load()
        segments, _ = model.transcribe(audio, language="en", vad_filter=True, beam_size=1)
        return " ".join(s.text.strip() for s in segments).strip()

    def _session(self, mode: str, hotkey: str) -> None:
        try:
            self.on_state("listening")
            audio = self._record(hotkey)
            if len(audio) < SAMPLE_RATE * MIN_SECONDS:
                self.on_state("idle")
                return
            self.on_state("transcribing")
            text = cleanup(self.transcribe(audio))
            del audio  # nothing kept
            self.on_state("idle")
            if not text:
                return
            if mode == "dictate":
                import keyboard

                keyboard.write(text + " ", delay=0.002)
            else:
                self.on_ask(text)
        except Exception as e:
            self.on_state(f"error:{type(e).__name__}: {str(e)[:120]}")
        finally:
            self._busy.release()
