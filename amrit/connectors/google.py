"""Google: Gmail, Calendar and Tasks through your own OAuth client.

  * client file: ~/.amrit/credentials.json (downloaded from Google Cloud, never in the repo)
  * sign-in: `amrit google login` opens your browser once; the refresh token goes into the
    OS keyring, not a token.json file
  * while the OAuth app is in Testing, Google expires the sign-in after 7 days; Amrit then
    raises NeedsLogin and tells you to run `amrit google login` again

Reads happen freely. create_* functions write to your account and are only called after
you approve a card (Phase 5).
"""

from __future__ import annotations

import base64
import json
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


class NeedsLogin(RuntimeError):
    pass


def client_file() -> Path:
    return config.home() / "credentials.json"


def _keyring():
    import keyring

    return keyring


def login() -> str:
    """Interactive browser sign-in. Run from the CLI, not the daemon."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    f = client_file()
    if not f.exists():
        raise NeedsLogin(f"Put your OAuth client file at {f} first (Desktop app type).")
    flow = InstalledAppFlow.from_client_secrets_file(str(f), SCOPES)
    creds = flow.run_local_server(port=0, open_browser=True,
                                  authorization_prompt_message="Opening your browser to sign in to Google…",
                                  success_message=f"{bot_name()} is connected. You can close this tab.")
    if not creds.refresh_token:
        raise NeedsLogin(f"Google returned no refresh token; remove {bot_name()}'s access at "
                         "myaccount.google.com/permissions and log in again.")
    _keyring().set_password(SERVICE, KEYRING_USER, json.dumps(
        {"refresh_token": creds.refresh_token, "scopes": list(creds.scopes or SCOPES)}))
    return _whoami(creds)


def logout() -> None:
    for service in (SERVICE, *LEGACY_SERVICES):
        try:
            _keyring().delete_password(service, KEYRING_USER)
        except Exception:
            pass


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


def credentials():
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    raw = _saved()
    if not raw:
        raise NeedsLogin("Google isn't connected. Run: amrit google login")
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
                         "Run: amrit google login") from e
    return creds


def _svc(name: str, version: str, creds=None):
    from googleapiclient.discovery import build

    return build(name, version, credentials=creds or credentials(), cache_discovery=False)


def _whoami(creds) -> str:
    try:
        return _svc("gmail", "v1", creds).users().getProfile(userId="me").execute()["emailAddress"]
    except Exception:
        return "connected"


def account() -> str:
    return _whoami(credentials())


# ---- Gmail -----------------------------------------------------------------

def gmail_search(query: str, max_results: int = 10) -> list[dict]:
    g = _svc("gmail", "v1")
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
        })
    return out


def gmail_body(msg_id: str, max_chars: int = 6000) -> str:
    g = _svc("gmail", "v1")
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

def calendar_upcoming(days: int = 7, max_results: int = 25) -> list[dict]:
    now = datetime.now(timezone.utc)
    items = _svc("calendar", "v3").events().list(
        calendarId="primary", timeMin=now.isoformat(),
        timeMax=(now + timedelta(days=days)).isoformat(), singleEvents=True,
        orderBy="startTime", maxResults=max_results).execute().get("items", [])
    return [{
        "id": e["id"], "summary": e.get("summary", "(no title)"),
        "start": e["start"].get("dateTime") or e["start"].get("date"),
        "end": e["end"].get("dateTime") or e["end"].get("date"),
        "all_day": "date" in e["start"], "location": e.get("location", ""),
        "url": e.get("htmlLink", ""),
    } for e in items]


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
    return "\n".join(f"- {'[unread] ' if m['unread'] else ''}{m['from'][:40]} | {m['subject'][:80]}"
                     f" | {m['snippet'][:140]}" for m in mails) or "No matching mail."


def calendar_text(events: list[dict]) -> str:
    return "\n".join(f"- {e['start'][:16].replace('T', ' ')} {e['summary']}"
                     + (f" @ {e['location']}" if e["location"] else "") for e in events) \
        or "No events."


def tasks_text(tasks: list[dict]) -> str:
    return "\n".join(f"- {t['title']}" + (f" (due {t['due'][:10]})" if t["due"] else "")
                     for t in tasks) or "No open tasks."
