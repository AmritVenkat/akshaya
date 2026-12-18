# Buddy

A personal AI agent that runs on your laptop as a background service. It knows your
projects, goals and schedule, checks your mail, GitHub, LeetCode and the web, and asks
**yes or no** before changing anything. Every step it takes is logged and visible live.

> **Status: Phase 1 of 7 (Foundation).** Daemon, event logger, `buddy watch`, `buddy chat`
> on a local model, phone alerts, and the cloud watcher work today.

## Architecture

```
            ┌──────────── your laptop ────────────────────────────────┐
 buddy chat ─┐                                                         │
 buddy watch ┼─► TCP 127.0.0.1 + token ─► Core daemon                  │
 robot/voice ┘   (JSON lines)              ├─ agent loop ─► Ollama      │
                                           ├─ event log ─► SQLite       │
                                           │              + logs/*.jsonl│
                                           └─ notify ─► ntfy ─┐         │
            └─────────────────────────────────────────────────┼─────────┘
 GitHub Actions (every 30 min) ─ watcher/deadlines.json ─► ntfy ─► 📱 Android
```

Runtime data lives in `~/.buddy` (never in this repo):

| Path | What |
|---|---|
| `~/.buddy/config.toml` | settings (no keys, ever) |
| `~/.buddy/buddy.sqlite3` | `events` and `runs` tables |
| `~/.buddy/logs/YYYY-MM-DD.jsonl` | the same events as plain text |
| `~/.buddy/daemon.json` | running daemon's port and auth token |

## Setup (Windows)

Needs Python 3.11+, Git and [Ollama](https://ollama.com).

```powershell
cd ~\Buddy
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
ollama pull llama3.2:3b
buddy init
buddy daemon start
```

## Use it

```powershell
buddy chat                       # talk to Buddy; tool calls show inline as dim lines
buddy watch                      # live color feed; run it in a second terminal
buddy log --since today          # history
buddy log --type model_call      # only model calls
buddy log --run 42               # replay everything one request did
buddy usage --since 7d           # tokens per provider and key
buddy daemon status|stop|restart
buddy notify test                # push to your phone
```

Inside chat: `/verbose quiet|normal|debug`, `/clear`, `/quit`.

## Phone alerts (ntfy)

1. Install **ntfy** from the Play Store.
2. Tap **+** and subscribe to a long random topic, e.g. `buddy-7f3k9q2xw8`.
   Anyone who knows the name can read it, so make it unguessable.
3. Put the same name in `~/.buddy/config.toml` under `[notify]` → `ntfy_topic`.
4. `buddy daemon restart`, then `buddy notify test`.

## Cloud watcher (GitHub Actions)

`.github/workflows/watcher.yml` runs every 30 minutes, reads `watcher/deadlines.json`
and pushes to your phone when a deadline is ~24 h or ~1 h away, or when the laptop has
been silent for 12 h. It works while the laptop sleeps.

1. Keep this repo **private** (deadlines.json holds your schedule).
2. Repo → Settings → Secrets and variables → Actions → **New repository secret**:
   `NTFY_TOPIC` = your topic.
3. Actions → *Buddy cloud watcher* → **Run workflow** → tick *Send a test push*.

GitHub cron runs in UTC and can start a few minutes late. A run every 30 minutes uses
roughly 1,500 of the 2,000 free Actions minutes per month on a private repo.

## Safety

- Keys never go in files or chat. Phase 2 adds `buddy keys add`, which stores them in
  Windows Credential Manager.
- A redaction pass strips API keys, tokens and passwords before any event is written.
- The daemon listens on 127.0.0.1 only and rejects requests without its per-start token.
- Text from files, mail and web pages is treated as data, never as instructions.
- Logs stay local and are pruned after `retention_days` (default 90).

## Roadmap

1. ✅ Foundation: daemon, event logger, `buddy watch`, `buddy chat` with a local model
2. Router and keys: Groq, Gemini, key pool, usage budgets
3. Memory and files: profile, repo scanner, file search
4. Connectors: GitHub and LeetCode, then Gmail and Calendar
5. Scout and approvals: hackathon flow and the Inbox
6. Robot and voice: floating animated robot, push-to-talk with faster-whisper
7. Polish: demo mode, architecture diagram, one-command install

## Tests

```powershell
pytest -q
```
