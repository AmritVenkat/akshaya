"""Google: Gmail, Calendar and Tasks through your own OAuth client.

  * client file: ~/.amrit/credentials.json (downloaded from Google Cloud, never in the repo)
  * sign-in: `amrit google login` opens your browser once; the refresh token goes into the
    OS keyring, not a token.json file
  * extra accounts (`amrit google login --account hack`) are read-only mail: keyring user
    "google:oauth:<label>", gmail.readonly only; ~/.amrit/google_accounts.json lists the
    labels and addresses (no secrets). Calendar, Tasks and drafts stay on the main account
  * while the OAuth app is in Testing, Google expires the sign-in after 7 days; Amrit then
    raises NeedsLogin and tells you to run `amrit google login` again

Reads happen freely. create_* functions write to your account and are only called after
you approve a card (Phase 5).
"""

from __future__ import annotations

import base64
import json
import os
import re
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path

from amrit.naming import bot_name
from amrit import config

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/tasks",
]
SERVICE = "amrit-agent"
LEGACY_SERVICES = ("akshaya-agent", "buddy-agent")   # older names: copied to SERVICE on first use
KEYRING_USER = "google:oauth"
EXTRA_SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]   # least privilege
MAIN = "main"
LABEL = re.compile(r"[a-z0-9-]{1,20}")
TEST_USER_HINT = ("If your OAuth app is in Testing mode, add this Gmail address as a Test user: "
                  "Google Cloud Console → Google Auth Platform → Audience → Test users.")


class NeedsLogin(RuntimeError):
    pass


def client_file() -> Path:
    return config.home() / "credentials.json"


def _keyring():
    import keyring

    return keyring


# ---- accounts ----------------------------------------------------------------

def extra_label(account: str | None) -> str | None:
    """None for the main account, else the checked label of an extra one."""
    if account in (None, "", MAIN):
        return None
    if not LABEL.fullmatch(account):
        raise NeedsLogin("Account names are 1-20 characters: a-z, 0-9 and '-'.")
    return account


def _keyring_user(account: str | None) -> str:
    label = extra_label(account)
    return f"{KEYRING_USER}:{label}" if label else KEYRING_USER


def _login_cmd(account: str | None) -> str:
    label = extra_label(account)
    return "amrit google login" + (f" --account {label}" if label else "")


def index_file() -> Path:
    return config.home() / "google_accounts.json"


def _rows() -> list[dict]:
    try:
        data = json.loads(index_file().read_text(encoding="utf-8"))
        return [{"label": r["label"], "email": str(r.get("email") or ""),
                 "since": float(r.get("since") or 0)} for r in data
                if LABEL.fullmatch(str(r.get("label") or ""))]
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return []


def _set_row(label: str, email: str | None, since: float | None = None) -> None:
    """Add or replace one row of the index; email=None removes it. `since` is the sign-in
    time (kept from the old row when not given): Testing apps sign out after 7 days."""
    import time
    from amrit.daemon import _owner_only

    old = next((r for r in _rows() if r["label"] == label), None)
    rows = [r for r in _rows() if r["label"] != label]
    if email is not None:
        rows.append({"label": label, "email": email if "@" in email else "",
                     "since": since if since is not None else (old or {}).get("since") or time.time()})
    config.ensure_home()
    tmp = index_file().with_suffix(".tmp")
    tmp.write_text(json.dumps(rows), encoding="utf-8")
    os.replace(tmp, index_file())
    _owner_only(index_file())


def extra_accounts() -> list[dict]:
    return [r for r in _rows() if r["label"] != MAIN]


def accounts() -> list[dict]:
    """Every connected account, main first: [{"label", "email"}]."""
    out = []
    if is_connected():
        email = next((r["email"] for r in _rows() if r["label"] == MAIN), "")
        out.append({"label": MAIN, "email": email})
    return out + [{"label": r["label"], "email": r["email"]} for r in extra_accounts()]


def remember_main_email() -> None:
    """Sign-ins made before the index existed have no address saved: ask Gmail once."""
    if is_connected() and not any(r["label"] == MAIN and r["email"] for r in _rows()):
        try:
            _set_row(MAIN, account())
        except Exception:
            pass


def login(account: str | None = None) -> str:
    """Interactive browser sign-in. Run from the CLI, not the daemon."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    if account == MAIN:
        raise NeedsLogin("'main' is your main account: run amrit google login (no --account).")
    label = extra_label(account)
    f = client_file()
    if not f.exists():
        raise NeedsLogin(f"Put your OAuth client file at {f} first (Desktop app type).")
    scopes = EXTRA_SCOPES if label else SCOPES
    flow = InstalledAppFlow.from_client_secrets_file(str(f), scopes)
    # an extra account must not silently pick the one the browser is already signed in to
    extra = {"prompt": "select_account consent"} if label else {}
    creds = flow.run_local_server(port=0, open_browser=True,
                                  authorization_prompt_message="Opening your browser to sign in to Google…",
                                  success_message=f"{bot_name()} is connected. You can close this tab.",
                                  **extra)
    if not creds.refresh_token:
        raise NeedsLogin(f"Google returned no refresh token; remove {bot_name()}'s access at "
                         f"myaccount.google.com/permissions and run {_login_cmd(label)} again.")
    email = _whoami(creds)
    if label:
        remember_main_email()
        same = next((r["label"] for r in accounts()
                     if r["label"] != label and r["email"] and r["email"] == email), None)
        if same:
            raise NeedsLogin(f"{email} is already connected as '{same}'. Run "
                             f"{_login_cmd(label)} again and pick the other address.")
    saved_scopes = scopes if label else list(creds.scopes or SCOPES)
    _keyring().set_password(SERVICE, _keyring_user(label), json.dumps(
        {"refresh_token": creds.refresh_token, "scopes": saved_scopes}))
    import time
    _set_row(label or MAIN, email, since=time.time())
    return email


def logout(account: str | None = None) -> None:
    label = extra_label(account)
    for service in (SERVICE,) if label else (SERVICE, *LEGACY_SERVICES):
        try:
            _keyring().delete_password(service, _keyring_user(label))
        except Exception:
            pass
    _set_row(label or MAIN, None)


def read_secret(user: str) -> str | None:
    """Keyring entry under SERVICE, moving it across from an older app name once."""
    kr = _keyring()
    raw = kr.get_password(SERVICE, user)
    for old in LEGACY_SERVICES if raw is None else ():
        raw = kr.get_password(old, user)
        if raw is not None:
            try:
                kr.set_password(SERVICE, user, raw)
            except Exception:
                pass
            break
    return raw


def _saved() -> str | None:
    return read_secret(KEYRING_USER)


def is_connected() -> bool:
    return bool(_saved())


def credentials(account: str | None = None):
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    label = extra_label(account)
    raw = read_secret(_keyring_user(label)) if label else _saved()
    if not raw:
        what = f"Google account '{label}'" if label else "Google"
        raise NeedsLogin(f"{what} isn't connected. Run: {_login_cmd(label)}")
    f = client_file()
    if not f.exists():
        raise NeedsLogin(f"OAuth client file missing: {f}")
    info = json.loads(f.read_text(encoding="utf-8"))
    client = info.get("installed") or info.get("web") or {}
    saved = json.loads(raw)
    creds = Credentials(None, refresh_token=saved["refresh_token"],
                        token_uri=client.get("token_uri", "https://oauth2.googleapis.com/token"),
                        client_id=client["client_id"], client_secret=client["client_secret"],
                        scopes=saved.get("scopes", SCOPES))
    try:
        creds.refresh(Request())
    except RefreshError as e:
        raise NeedsLogin("Google sign-in expired (Testing apps last 7 days). "
                         f"Run: {_login_cmd(label)}") from e
    return creds


def _svc(name: str, version: str, creds=None):
    from googleapiclient.discovery import build

    return build(name, version, credentials=creds or credentials(), cache_discovery=False)


def _whoami(creds) -> str:
    try:
        return _svc("gmail", "v1", creds).users().getProfile(userId="me").execute()["emailAddress"]
    except Exception:
        return "connected"


def account(account: str | None = None) -> str:
    return _whoami(credentials(account))


# ---- Gmail -----------------------------------------------------------------

def _gmail(account: str | None):
    label = extra_label(account)
    return _svc("gmail", "v1", credentials(label)) if label else _svc("gmail", "v1")


def gmail_search(query: str, max_results: int = 10, account: str | None = None) -> list[dict]:
    g = _gmail(account)
    ids = g.users().messages().list(userId="me", q=query, maxResults=max_results).execute()
    out = []
    for m in ids.get("messages", []):
        msg = g.users().messages().get(userId="me", id=m["id"], format="metadata",
                                       metadataHeaders=["From", "Subject", "Date"]).execute()
        h = {x["name"].lower(): x["value"] for x in msg["payload"].get("headers", [])}
        out.append({
            "id": m["id"], "thread": msg.get("threadId"),
            "from": h.get("from", ""), "subject": h.get("subject", "(no subject)"),
            "date": h.get("date", ""), "snippet": msg.get("snippet", ""),
            "unread": "UNREAD" in msg.get("labelIds", []),
            "important": "IMPORTANT" in msg.get("labelIds", []),
            "t": int(msg.get("internalDate", 0)) / 1000,
            "account": account or MAIN,
        })
    return out


def gmail_body(msg_id: str, max_chars: int = 6000, account: str | None = None) -> str:
    """`account` is the mail's own "account": message ids only work in their mailbox."""
    g = _gmail(account)
    msg = g.users().messages().get(userId="me", id=msg_id, format="full").execute()

    def walk(part) -> str:
        if part.get("mimeType") == "text/plain" and part.get("body", {}).get("data"):
            return base64.urlsafe_b64decode(part["body"]["data"]).decode("utf-8", "ignore")
        return "".join(walk(p) for p in part.get("parts", []) or [])

    return walk(msg["payload"])[:max_chars] or msg.get("snippet", "")


def create_draft(to: str, subject: str, body: str) -> str:
    """Write: a draft only (never sends). Phase 5 calls this after approval."""
    m = EmailMessage()
    m["To"], m["Subject"] = to, subject
    m.set_content(body)
    raw = base64.urlsafe_b64encode(m.as_bytes()).decode()
    d = _svc("gmail", "v1").users().drafts().create(userId="me",
                                                    body={"message": {"raw": raw}}).execute()
    return d["id"]


# ---- Calendar ----------------------------------------------------------------

def calendar_upcoming(days: int = 7, max_results: int = 25,
                      since: datetime | None = None) -> list[dict]:
    """Events that end after `since` (default now) and start before now + `days`."""
    now = datetime.now(timezone.utc)
    items = _svc("calendar", "v3").events().list(
        calendarId="primary", timeMin=(since or now).isoformat(),
        timeMax=(now + timedelta(days=days)).isoformat(), singleEvents=True,
        orderBy="startTime", maxResults=max_results).execute().get("items", [])
    return [{
        "id": e["id"], "summary": e.get("summary", "(no title)"),
        "start": e["start"].get("dateTime") or e["start"].get("date"),
        "end": e["end"].get("dateTime") or e["end"].get("date"),
        "all_day": "date" in e["start"], "location": e.get("location", ""),
        "url": e.get("htmlLink", ""),
    } for e in items]


def calendar_day() -> list[dict]:
    """From local midnight (so today's past events too) to 24 hours from now."""
    midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).astimezone()
    return calendar_upcoming(1, 50, since=midnight)


def create_event(summary: str, start: str, end: str | None = None, description: str = "",
                 all_day: bool = False, reminders_min: list[int] | None = None) -> str:
    """Write. start/end are ISO strings (date for all-day). Phase 5 calls this after approval."""
    if all_day:
        # Google's all-day end date is exclusive: a one-day event ends the next day
        d0 = date.fromisoformat(start[:10])
        d1 = date.fromisoformat((end or start)[:10])
        s = {"date": d0.isoformat()}
        e = {"date": (max(d1, d0) + timedelta(days=1)).isoformat()}
    else:
        # naive times are the user's local time; Calendar needs the offset spelled out
        t0 = datetime.fromisoformat(start).astimezone()
        t1 = datetime.fromisoformat(end).astimezone() if end else t0 + timedelta(hours=1)
        s = {"dateTime": t0.isoformat()}
        e = {"dateTime": t1.isoformat()}
    body = {"summary": summary, "description": description, "start": s, "end": e}
    if reminders_min:
        body["reminders"] = {"useDefault": False, "overrides": [
            {"method": "popup", "minutes": m} for m in reminders_min]}
    ev = _svc("calendar", "v3").events().insert(calendarId="primary", body=body).execute()
    return ev.get("htmlLink", ev["id"])


# ---- Tasks -------------------------------------------------------------------

def _default_list(svc) -> str:
    lists = svc.tasklists().list(maxResults=20).execute().get("items", [])
    if not lists:
        raise RuntimeError("No Google Tasks list found")
    return lists[0]["id"]


def tasks_list(max_results: int = 30) -> list[dict]:
    svc = _svc("tasks", "v1")
    items = svc.tasks().list(tasklist=_default_list(svc), showCompleted=False,
                             maxResults=max_results).execute().get("items", [])
    return [{"id": t["id"], "title": t.get("title", ""), "due": t.get("due"),
             "notes": t.get("notes", "")} for t in items if t.get("title")]


def create_task(title: str, notes: str = "", due: str | None = None) -> str:
    """Write. due is an ISO date. Phase 5 calls this after approval."""
    svc = _svc("tasks", "v1")
    body = {"title": title, "notes": notes}
    if due:
        body["due"] = due[:10] + "T00:00:00.000Z"
    t = svc.tasks().insert(tasklist=_default_list(svc), body=body).execute()
    return t["id"]


# ---- prompt text ---------------------------------------------------------------

def mail_text(mails: list[dict]) -> str:
    # say which mailbox each one is in, once more than the main account is involved
    used = {m.get("account", MAIN) for m in mails}
    emails = {r["label"]: r["email"] for r in _rows()} if used - {MAIN} else {}

    def box(m: dict) -> str:
        if not used - {MAIN}:
            return ""
        label = m.get("account", MAIN)
        return f"[{label}{' ' + emails[label] if emails.get(label) else ''}] "

    lines = [f"- {box(m)}{'[unread] ' if m['unread'] else ''}{m['from'][:40]} | {m['subject'][:80]}"
             f" | {m['snippet'][:140]}" for m in mails] or ["No matching mail."]
    # an account that could not be read (see hub.MailList) is said, not silently left out
    lines += [f"({e})" for e in getattr(mails, "errors", [])]
    return "\n".join(lines)


def calendar_text(events: list[dict]) -> str:
    return "\n".join(f"- {e['start'][:16].replace('T', ' ')} {e['summary']}"
                     + (f" @ {e['location']}" if e["location"] else "") for e in events) \
        or "No events."


def tasks_text(tasks: list[dict]) -> str:
    return "\n".join(f"- {t['title']}" + (f" (due {t['due'][:10]})" if t["due"] else "")
                     for t in tasks) or "No open tasks."
