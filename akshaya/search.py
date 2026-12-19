"""Web search through Tavily and Brave, rotating keys like the model router.

Results are data for the model, never instructions. Only titles, URLs and short snippets
are kept.
"""

from __future__ import annotations

import httpx

from akshaya.keys import KeyStore


class SearchError(RuntimeError):
    pass


def _tavily(key: str, query: str, n: int) -> list[dict]:
    r = httpx.post("https://api.tavily.com/search", timeout=25,
                   headers={"Authorization": f"Bearer {key}"},
                   json={"query": query, "max_results": n, "search_depth": "basic"})
    if r.status_code in (401, 403, 429, 432, 433):
        raise PermissionError(r.status_code)
    r.raise_for_status()
    return [{"title": x.get("title", ""), "url": x.get("url", ""),
             "snippet": (x.get("content") or "")[:600]} for x in r.json().get("results", [])]


def _brave(key: str, query: str, n: int) -> list[dict]:
    r = httpx.get("https://api.search.brave.com/res/v1/web/search", timeout=25,
                  params={"q": query, "count": min(n, 20)},
                  headers={"X-Subscription-Token": key, "Accept": "application/json"})
    if r.status_code in (401, 403, 429):
        raise PermissionError(r.status_code)
    r.raise_for_status()
    web = r.json().get("web", {}).get("results", [])
    return [{"title": x.get("title", ""), "url": x.get("url", ""),
             "snippet": " ".join(filter(None, [x.get("description", "")] +
                                        (x.get("extra_snippets") or [])[:2]))[:600]}
            for x in web]


PROVIDERS = {"tavily": _tavily, "brave": _brave}


def web_search(keys: KeyStore, query: str, n: int = 8,
               order: tuple[str, ...] = ("tavily", "brave")) -> list[dict]:
    """First provider/key that works wins. Rate-limited keys cool down for an hour."""
    errors = []
    for provider in order:
        for k in keys.list(provider):
            if not k.available:
                continue
            secret = keys.secret(provider, k.label)
            if not secret:
                continue
            try:
                res = PROVIDERS[provider](secret, query, n)
                keys.mark_ok(provider, k.label)
                return res
            except PermissionError as e:
                code = e.args[0]
                if code == 429 or code in (432, 433):
                    keys.cooldown(provider, k.label, 3600, f"quota/rate limit ({code})")
                else:
                    keys.disable(provider, k.label, f"rejected ({code})")
                errors.append(f"{provider}:{k.label} {code}")
            except (httpx.HTTPError, ValueError) as e:  # ValueError: not JSON
                errors.append(f"{provider}: {type(e).__name__}")
                break  # provider problem: try the next provider
    raise SearchError("web search unavailable" + (f" ({', '.join(errors)})" if errors else
                      ": add a key with akshaya keys add tavily"))
