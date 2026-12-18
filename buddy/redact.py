"""Strip API keys, tokens and passwords before anything is written or sent."""

from __future__ import annotations

import re
from typing import Any

_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"gsk_[A-Za-z0-9]{20,}"), "[REDACTED:groq]"),
    (re.compile(r"AIza[0-9A-Za-z\-_]{30,}"), "[REDACTED:google]"),
    (re.compile(r"github_pat_[A-Za-z0-9_]{30,}"), "[REDACTED:github]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"), "[REDACTED:github]"),
    (re.compile(r"\btvly-[A-Za-z0-9\-_]{16,}"), "[REDACTED:tavily]"),
    (re.compile(r"\bsk-[A-Za-z0-9\-_]{20,}"), "[REDACTED:key]"),
    (re.compile(r"\bAQ\.[0-9A-Za-z\-_]{30,}"), "[REDACTED:google]"),
    (re.compile(r"\bGOCSPX-[0-9A-Za-z\-_]{20,}"), "[REDACTED:google-client-secret]"),
    (re.compile(r"\bbsk_(?:live|test)_[0-9A-Za-z\-_]{20,}"), "[REDACTED:brave]"),
    (re.compile(r"\bBSA[0-9A-Za-z\-_]{25,}"), "[REDACTED:brave]"),
    (re.compile(r"\bya29\.[0-9A-Za-z\-_]+"), "[REDACTED:google-token]"),
    (re.compile(r"\b1//[0-9A-Za-z\-_]{20,}"), "[REDACTED:google-refresh]"),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9\-_.=]{8,}"), "Bearer [REDACTED]"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
     "[REDACTED:private-key]"),
    (re.compile(r"(?i)\b(password|passwd|pwd|secret|api[_-]?key|access[_-]?token|client[_-]?secret)"
                r"(\s*[:=]\s*)(\"[^\"]*\"|'[^']*'|\S+)"), r"\1\2[REDACTED]"),
]

_SENSITIVE_KEYS = re.compile(
    r"(?i)^(password|passwd|pwd|secret|token|api[_-]?key|access[_-]?token|refresh[_-]?token|"
    r"client[_-]?secret|authorization|auth)$"
)


def redact(text: str) -> str:
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    return text


def redact_obj(obj: Any) -> Any:
    """Redact strings anywhere inside dicts/lists; blank out values of sensitive keys."""
    if isinstance(obj, str):
        return redact(obj)
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if isinstance(k, str) and _SENSITIVE_KEYS.match(k) and v not in (None, ""):
                out[k] = "[REDACTED]"
            else:
                out[k] = redact_obj(v)
        return out
    if isinstance(obj, (list, tuple)):
        return [redact_obj(v) for v in obj]
    return obj
