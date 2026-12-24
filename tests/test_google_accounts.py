"""Extra Gmail accounts (mail only): fake keyring, fake Gmail service, no network."""

import asyncio
import json

import pytest

from amrit import cli_connectors, config, scout as scout_mod
from amrit.connectors import google as gg
from amrit.hub import ConnectorError
from amrit.redact import redact
from amrit.scout import Scout

from tests.fakes import DictBackend
from tests.test_phase5 import SOON, setup

TOKEN = "1//0gFAKEfakeFAKEfakeFAKEfake-123456"


class _Call:
    def __init__(self, value):
        self.value = value

    def execute(self):
        return self.value


class FakeGmail:
    """users().getProfile / users().messages().list|get for one mailbox."""

    def __init__(self, email, mails=()):
        self.email, self.mails = email, dict(mails)   # id -> (subject, internalDate ms)

    def users(self):
        return self

    def messages(self):
        return self

    def getProfile(self, userId):
        return _Call({"emailAddress": self.email})

    def list(self, userId, q, maxResults):
        return _Call({"messages": [{"id": i} for i in list(self.mails)[:maxResults]]})

    def get(self, userId, id, format, metadataHeaders=None):
        subject, when = self.mails[id]
        return _Call({"internalDate": str(when), "snippet": subject, "payload": {
            "headers": [{"name": "Subject", "value": subject},
                        {"name": "From", "value": "Org <o@x>"}]}})


class World:
    """Fake keyring plus one fake mailbox per account; `signed_in` is who the browser picks."""

    def __init__(self, monkeypatch):
        self.kr = DictBackend()
        self.boxes = {"main": FakeGmail("me@x.com", {"m1": ("Main mail", 1000)}),
                      "hack": FakeGmail("hack@x.com", {"h1": ("Nova Hack is open", 2000)})}
        self.signed_in = "main"
        self.scopes, self.kwargs, self.broken = [], [], set()
        config.ensure_home()
        gg.client_file().write_text(json.dumps({"installed": {
            "client_id": "c", "client_secret": "s"}}), encoding="utf-8")
        monkeypatch.setattr(gg, "_keyring", lambda: self.kr)
        monkeypatch.setattr(gg, "credentials", self.credentials)
        monkeypatch.setattr(gg, "_svc", self.svc)
        from google_auth_oauthlib.flow import InstalledAppFlow

        world = self

        class Flow:
            def __init__(self, scopes):
                self.scopes = scopes

            def run_local_server(self, **kw):
                world.scopes.append(list(self.scopes))
                world.kwargs.append(kw)
                return type("C", (), {"refresh_token": TOKEN, "scopes": self.scopes,
                                      "box": world.signed_in})()

        monkeypatch.setattr(InstalledAppFlow, "from_client_secrets_file",
                            staticmethod(lambda f, scopes: Flow(scopes)))

    def credentials(self, account=None):
        label = account or "main"
        user = "google:oauth" + ("" if label == "main" else f":{label}")
        if label in self.broken or not self.kr.get_password(gg.SERVICE, user):
            raise gg.NeedsLogin(f"{label} sign-in expired")
        return type("C", (), {"box": label})()

    def svc(self, name, version, creds=None):
        return self.boxes[(creds or self.credentials()).box]

    def login(self, label=None):
        self.signed_in = label or "main"
        return gg.login(label)


def test_extra_login_is_mail_only_under_its_own_keyring_user(monkeypatch):
    w = World(monkeypatch)
    w.login()
    assert w.login("hack") == "hack@x.com"
    assert w.scopes == [gg.SCOPES, ["https://www.googleapis.com/auth/gmail.readonly"]]
    assert "select_account" in w.kwargs[1]["prompt"] and "prompt" not in w.kwargs[0]
    saved = json.loads(w.kr.get_password(gg.SERVICE, "google:oauth:hack"))
    assert saved["scopes"] == gg.EXTRA_SCOPES
    assert gg.accounts() == [{"label": "main", "email": "me@x.com"},
                             {"label": "hack", "email": "hack@x.com"}]
    assert TOKEN not in gg.index_file().read_text(encoding="utf-8")


def test_bad_labels_and_the_same_address_twice_are_refused(monkeypatch):
    w = World(monkeypatch)
    w.login()
    for bad in ("main", "Hack", "a b", "x" * 21, "a:b"):
        with pytest.raises(gg.NeedsLogin):
            gg.login(bad)
    w.signed_in = "main"   # picked the main address again in the browser
    with pytest.raises(gg.NeedsLogin, match="already connected"):
        gg.login("hack")
    assert w.kr.get_password(gg.SERVICE, "google:oauth:hack") is None


def test_hub_merges_accounts_and_survives_one_failing(monkeypatch):
    w = World(monkeypatch)
    w.login()
    *_, hub, _ = setup()
    assert [m["id"] for m in asyncio.run(hub.mail("q", 5))] == ["m1"]
    w.login("hack")   # no invalidate: the account set is part of the cache key
    mails = asyncio.run(hub.mail("q", 5))
    assert [(m["id"], m["account"]) for m in mails] == [("h1", "hack"), ("m1", "main")]
    text = gg.mail_text(mails)
    assert "[hack hack@x.com]" in text and "[main me@x.com]" in text
    assert [m["id"] for m in asyncio.run(hub.mail("q", 5, account="hack"))] == ["h1"]

    w.broken.add("hack")
    mails = asyncio.run(hub.mail("q", 5, force=True))
    assert [m["id"] for m in mails] == ["m1"]
    assert "'hack' unavailable" in mails.errors[0] and "unavailable" in gg.mail_text(mails)
    w.broken.add("main")
    with pytest.raises(ConnectorError):
        asyncio.run(hub.mail("q", 5, force=True))


def test_one_account_shows_no_account_tag(monkeypatch):
    w = World(monkeypatch)
    w.login()
    *_, hub, _ = setup()
    assert "[main" not in gg.mail_text(asyncio.run(hub.mail("q", 5)))


def test_scout_finds_a_hackathon_in_the_extra_account(monkeypatch):
    w = World(monkeypatch)
    w.login()
    w.login("hack")
    cfg, log, ks, router, mem, ap, hub, _ = setup()
    seen = []

    class Local:
        provider, model = "ollama", "fake-local"

        async def stream(self, messages):
            from amrit.llm import CallStats

            system, data = messages[0]["content"], messages[1]["content"]
            seen.append(data)
            self.last_stats = CallStats("ollama", "fake-local", 5, 2, 0.01)
            if "Extract hackathons" in system and "Nova Hack" in data:
                yield json.dumps([{"name": "Nova Hack", "deadline": SOON}])
            elif "You rank" in system:
                yield '[{"i": 0, "score": 9}]'
            else:
                yield "[]"

    router.clients["ollama"] = Local()
    monkeypatch.setattr(scout_mod, "web_search", lambda *a: [])
    res = asyncio.run(Scout(cfg, router, ks, ap, mem, hub, log).run("you"))
    assert [ap.get(c)["title"] for c in res["cards"]] == ["Nova Hack"]
    assert any("Main mail" in d and "Nova Hack" in d for d in seen)
    assert ap.get(res["cards"][0])["payload"]["source"] == "gmail"


def test_logout_removes_the_entry_and_the_row(monkeypatch):
    w = World(monkeypatch)
    w.login()
    w.login("hack")
    gg.logout("hack")
    assert w.kr.get_password(gg.SERVICE, "google:oauth:hack") is None
    assert [a["label"] for a in gg.accounts()] == ["main"] and gg.extra_accounts() == []
    assert w.kr.get_password(gg.SERVICE, "google:oauth")   # main untouched


def test_cli_accounts_and_test_user_hint(monkeypatch, capsys):
    w = World(monkeypatch)
    w.login()
    w.login("hack")
    monkeypatch.setattr(cli_connectors, "_google_changed", lambda: None)
    assert cli_connectors.google_cmd("accounts") == 0
    out = capsys.readouterr().out
    assert "hack@x.com" in out and "me@x.com" in out and "1//" not in out

    def denied(account=None):
        raise RuntimeError("(access_denied)")

    monkeypatch.setattr(gg, "login", denied)
    assert cli_connectors.google_cmd("login", "hack") == 1
    cap = capsys.readouterr()
    assert "read-only mail access" in cap.out and "Test users" in cap.err


def test_google_refresh_token_is_redacted():
    assert TOKEN not in redact(f'{{"refresh_token_x": "{TOKEN}"}} and {TOKEN}')


def test_signin_reminder_day_six_and_when_signed_out(monkeypatch):
    """Extra Gmail accounts: remind once a day from day 6, or at once when Google signed out."""
    import time
    from amrit.connectors import google as gg
    from tests.test_recipes import with_daemon

    now = time.time()
    rows = [{"label": "hack", "email": "h@example.edu", "since": now - 2 * 86400},
            {"label": "old", "email": "o@example.edu", "since": now - 6.2 * 86400}]
    monkeypatch.setattr(gg, "extra_accounts", lambda: rows)
    checked = []

    def creds(label=None):
        checked.append(label)
        if label == "old":
            raise gg.NeedsLogin("expired")

    monkeypatch.setattr(gg, "credentials", creds)
    sent = []

    async def fn(d):
        async def notify(msg, title=None, **kw):
            sent.append(msg)
            return True
        d._notify = notify
        assert await d._google_signin_reminders(now) == ["old"]      # day 2: quiet, no check
        assert checked == ["old"] and "amrit google login --account old" in sent[0]
        assert "signed out" in sent[0]
        assert await d._google_signin_reminders(now + 60) == []      # once a day
        rows[0]["since"] = now - 6 * 86400                            # hack reaches day 6
        assert await d._google_signin_reminders(now + 120) == ["hack"]
        assert "signs out soon" in sent[1]
        await client_privacy(d)
        rows[0]["since"] = now - 9 * 86400
        assert await d._google_signin_reminders(now + 2 * 86400) == ["hack", "old"]  # next day

    async def client_privacy(d):
        d.router.set_privacy(True)    # local-only: no network check, reminder still logged

    with_daemon(fn)
