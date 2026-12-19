"""Test doubles: an in-memory keyring and scriptable cloud models."""

from akshaya.llm import CallStats
from akshaya.providers import AuthFailed, ProviderError, RateLimited


class DictBackend:
    def __init__(self):
        self.store = {}

    def get_password(self, service, username):
        return self.store.get((service, username))

    def set_password(self, service, username, password):
        self.store[(service, username)] = password

    def delete_password(self, service, username):
        self.store.pop((service, username), None)


class ScriptedCloud:
    """Behaves per key: behaviour[secret] in {"ok", "429", "401", "500"}."""

    def __init__(self, provider, behaviour, text="cloud answer"):
        self.provider = provider
        self.model = f"{provider}-model"
        self.behaviour = behaviour
        self.text = text
        self.calls = []
        self.last_stats = CallStats(provider, self.model)

    async def stream(self, messages, api_key):
        self.calls.append(api_key)
        b = self.behaviour.get(api_key, "ok")
        if b == "429":
            raise RateLimited("slow down", 429, 30)
        if b == "401":
            raise AuthFailed("bad key", 401)
        if b == "500":
            raise ProviderError("server error", 500)
        yield self.text
        self.last_stats = CallStats(self.provider, self.model, 10, 3, 0.01)


class FakeLocal:
    provider = "ollama"
    model = "fake-local"

    def __init__(self):
        self.calls = 0
        self.last_stats = CallStats("ollama", "fake-local")

    async def stream(self, messages):
        self.calls += 1
        yield "local answer"
        self.last_stats = CallStats("ollama", "fake-local", 5, 2, 0.01)
