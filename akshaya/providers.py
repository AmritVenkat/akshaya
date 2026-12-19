"""Cloud model clients: Groq (OpenAI-compatible) and Gemini (native REST).

Each `stream()` takes the API key per call, so the router can rotate keys.
Errors are typed so the router knows whether to rotate, disable or fall back.
"""

from __future__ import annotations

import json
import time
from typing import AsyncIterator

import httpx

from akshaya.llm import CallStats


class ProviderError(RuntimeError):
    def __init__(self, message: str, status: int = 0, retry_after: float | None = None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


class RateLimited(ProviderError):
    pass


class AuthFailed(ProviderError):
    pass


def _retry_after(resp: httpx.Response) -> float | None:
    v = resp.headers.get("retry-after")
    try:
        return float(v) if v else None
    except ValueError:
        return None


async def _raise_for(resp: httpx.Response, provider: str) -> None:
    if resp.status_code < 400:
        return
    body = (await resp.aread()).decode(errors="replace")[:300]
    msg = f"{provider} HTTP {resp.status_code}: {body}"
    if resp.status_code == 429:
        raise RateLimited(msg, 429, _retry_after(resp))
    if resp.status_code in (401, 403):
        raise AuthFailed(msg, resp.status_code)
    raise ProviderError(msg, resp.status_code, _retry_after(resp))


async def _sse_lines(resp: httpx.Response) -> AsyncIterator[dict]:
    async for line in resp.aiter_lines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if not data or data == "[DONE]":
            continue
        try:
            yield json.loads(data)
        except ValueError:
            continue


def _estimate(text: str) -> int:
    return max(1, len(text) // 4)


class GroqChat:
    provider = "groq"
    URL = "https://api.groq.com/openai/v1/chat/completions"

    def __init__(self, model: str, timeout: float = 120.0):
        self.model = model
        self.timeout = timeout
        self.last_stats = CallStats(self.provider, model)

    async def stream(self, messages: list[dict], api_key: str) -> AsyncIterator[str]:
        self.last_stats = st = CallStats(self.provider, self.model)
        started = time.perf_counter()
        body = {"model": self.model, "messages": messages, "stream": True,
                "stream_options": {"include_usage": True}}
        out: list[str] = []
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as c:
                async with c.stream("POST", self.URL, json=body,
                                    headers={"Authorization": f"Bearer {api_key}"}) as resp:
                    await _raise_for(resp, "groq")
                    async for chunk in _sse_lines(resp):
                        if chunk.get("error"):
                            raise ProviderError(f"groq: {chunk['error']}")
                        for ch in chunk.get("choices") or []:
                            piece = (ch.get("delta") or {}).get("content") or ""
                            if piece:
                                out.append(piece)
                                yield piece
                        usage = chunk.get("usage") or (chunk.get("x_groq") or {}).get("usage")
                        if usage:
                            st.prompt_tokens = int(usage.get("prompt_tokens", 0))
                            st.output_tokens = int(usage.get("completion_tokens", 0))
        except httpx.TransportError as e:
            raise ProviderError(f"groq network error: {e}") from e
        finally:
            st.duration_s = time.perf_counter() - started
            if not st.output_tokens and out:
                st.output_tokens = _estimate("".join(out))
                st.prompt_tokens = _estimate(json.dumps(messages))
                st.extra["estimated"] = True


class GeminiChat:
    provider = "gemini"
    BASE = "https://generativelanguage.googleapis.com/v1beta/models"

    def __init__(self, model: str, timeout: float = 180.0):
        self.model = model
        self.timeout = timeout
        self.last_stats = CallStats(self.provider, model)

    @staticmethod
    def _convert(messages: list[dict]) -> dict:
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        contents = [
            {"role": "model" if m["role"] == "assistant" else "user",
             "parts": [{"text": m["content"]}]}
            for m in messages if m["role"] in ("user", "assistant")
        ]
        body: dict = {"contents": contents}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        return body

    async def stream(self, messages: list[dict], api_key: str) -> AsyncIterator[str]:
        self.last_stats = st = CallStats(self.provider, self.model)
        started = time.perf_counter()
        url = f"{self.BASE}/{self.model}:streamGenerateContent?alt=sse"
        out: list[str] = []
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as c:
                async with c.stream("POST", url, json=self._convert(messages),
                                    headers={"x-goog-api-key": api_key}) as resp:
                    await _raise_for(resp, "gemini")
                    async for chunk in _sse_lines(resp):
                        if chunk.get("error"):
                            raise ProviderError(f"gemini: {chunk['error']}")
                        for cand in chunk.get("candidates") or []:
                            for part in (cand.get("content") or {}).get("parts") or []:
                                piece = part.get("text") or ""
                                if piece and not part.get("thought"):
                                    out.append(piece)
                                    yield piece
                        usage = chunk.get("usageMetadata")
                        if usage:
                            st.prompt_tokens = int(usage.get("promptTokenCount", 0))
                            st.output_tokens = int(usage.get("candidatesTokenCount", 0)
                                                   + usage.get("thoughtsTokenCount", 0))
        except httpx.TransportError as e:
            raise ProviderError(f"gemini network error: {e}") from e
        finally:
            st.duration_s = time.perf_counter() - started
            if not st.output_tokens and out:
                st.output_tokens = _estimate("".join(out))
                st.prompt_tokens = _estimate(json.dumps(messages))
                st.extra["estimated"] = True
