"""Model clients. Phase 1: local Ollama only. Phase 2 adds Groq, Gemini and the router."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import AsyncIterator, Protocol

import httpx


@dataclass
class CallStats:
    provider: str
    model: str
    prompt_tokens: int = 0
    output_tokens: int = 0
    duration_s: float = 0.0
    extra: dict = field(default_factory=dict)

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.output_tokens


class ChatModel(Protocol):
    provider: str
    model: str

    def stream(self, messages: list[dict]) -> AsyncIterator[str]: ...

    @property
    def last_stats(self) -> CallStats: ...


class ModelError(RuntimeError):
    pass


class OllamaChat:
    provider = "ollama"

    def __init__(self, url: str, model: str, timeout: float = 300.0, keep_alive: str = "2m",
                 extra_models: tuple = ()):
        self.url = url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.keep_alive = keep_alive          # Ollama frees the RAM after this much idle time
        self.extra_models = extra_models      # e.g. the embedding model, unloaded together
        self._stats = CallStats(self.provider, model)

    def unload(self) -> None:
        """Drop the models from RAM now. Errors are ignored: Ollama may not be running."""
        import httpx

        for m in (self.model, *self.extra_models):
            for path, body in (("/api/generate", {"model": m, "keep_alive": 0}),
                               ("/api/embed", {"model": m, "input": "", "keep_alive": 0})):
                try:
                    if httpx.post(self.url + path, json=body, timeout=10).status_code == 200:
                        break
                except httpx.HTTPError:
                    break

    @property
    def last_stats(self) -> CallStats:
        return self._stats

    async def stream(self, messages: list[dict]) -> AsyncIterator[str]:
        self._stats = CallStats(self.provider, self.model)
        started = time.perf_counter()
        body = {"model": self.model, "messages": messages, "stream": True,
                "keep_alive": self.keep_alive}
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                async with client.stream("POST", f"{self.url}/api/chat", json=body) as resp:
                    if resp.status_code == 404:
                        raise ModelError(
                            f"Ollama has no model {self.model!r}. Run: ollama pull {self.model}"
                        )
                    if resp.status_code >= 400:
                        text = (await resp.aread()).decode(errors="replace")[:300]
                        raise ModelError(f"Ollama error {resp.status_code}: {text}")
                    async for line in resp.aiter_lines():
                        if not line.strip():
                            continue
                        chunk = json.loads(line)
                        if chunk.get("error"):
                            raise ModelError(f"Ollama: {chunk['error']}")
                        piece = chunk.get("message", {}).get("content", "")
                        if piece:
                            yield piece
                        if chunk.get("done"):
                            self._stats.prompt_tokens = int(chunk.get("prompt_eval_count", 0))
                            self._stats.output_tokens = int(chunk.get("eval_count", 0))
        except httpx.ConnectError as e:
            raise ModelError(
                f"Can't reach Ollama at {self.url}. Is it running? Start the Ollama app."
            ) from e
        except (httpx.HTTPError, ValueError) as e:  # timeouts, broken stream, bad JSON line
            raise ModelError(f"Ollama: {type(e).__name__}: {str(e)[:120]}") from e
        finally:
            self._stats.duration_s = time.perf_counter() - started


async def ollama_models(url: str) -> list[str]:
    async with httpx.AsyncClient(timeout=5) as client:
        r = await client.get(f"{url.rstrip('/')}/api/tags")
        r.raise_for_status()
        return [m["name"] for m in r.json().get("models", [])]
