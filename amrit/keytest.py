"""`amrit keys test`: one tiny real request per key, to prove it works."""

from __future__ import annotations

import httpx

from amrit.providers import GeminiChat


def check_key(provider: str, secret: str, cfg) -> tuple[bool, str]:
    try:
        if provider == "groq":
            r = httpx.get("https://api.groq.com/openai/v1/models",
                          headers={"Authorization": f"Bearer {secret}"}, timeout=15)
            ok = r.status_code == 200
            return ok, (f"{len(r.json().get('data', []))} models" if ok else f"HTTP {r.status_code}")
        if provider == "gemini":
            r = httpx.get(f"{GeminiChat.BASE}/{cfg.gemini_model}",
                          headers={"x-goog-api-key": secret}, timeout=15)
            ok = r.status_code == 200
            return ok, (f"{cfg.gemini_model} reachable" if ok else
                        f"HTTP {r.status_code}: {r.text[:120]}")
        if provider == "tavily":
            r = httpx.post("https://api.tavily.com/search",
                           headers={"Authorization": f"Bearer {secret}"},
                           json={"query": "hackathon", "max_results": 1}, timeout=20)
            return r.status_code == 200, f"HTTP {r.status_code}"
        if provider == "brave":
            r = httpx.get("https://api.search.brave.com/res/v1/web/search",
                          params={"q": "hackathon", "count": 1},
                          headers={"X-Subscription-Token": secret, "Accept": "application/json"},
                          timeout=20)
            return r.status_code == 200, f"HTTP {r.status_code}"
        if provider == "telegram":
            try:
                r = httpx.get(f"https://api.telegram.org/bot{secret}/getMe", timeout=15)
            except httpx.HTTPError as e:   # the URL holds the token: never print it
                return False, f"network error: {type(e).__name__}"
            return r.status_code == 200, f"HTTP {r.status_code}"
        if provider == "github":
            r = httpx.get("https://api.github.com/user",
                          headers={"Authorization": f"Bearer {secret}"}, timeout=15)
            ok = r.status_code == 200
            return ok, (f"user {r.json().get('login')}" if ok else f"HTTP {r.status_code}")
    except httpx.HTTPError as e:
        return False, f"network error: {e}"
    return False, "no test for this provider"

