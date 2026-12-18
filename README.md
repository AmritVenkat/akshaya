# Buddy

A personal AI agent that runs on your laptop as a background service. It knows your
projects, goals and schedule, checks your mail, GitHub, LeetCode and the web, and asks
**yes or no** before changing anything. Every step it takes is logged and visible live.

> **Status: Phase 4 of 7.** Daemon, event log, live feed, chat, phone alerts, cloud watcher,
> key pool and model router, memory, projects, file search, and GitHub / LeetCode / Gmail /
> Calendar / Tasks connectors work today.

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

To run `buddy` from any folder without activating the venv, `buddy init` creates
`~/.buddy/bin/buddy.cmd`. Add that folder to your user PATH once, then open a new terminal:

```powershell
[Environment]::SetEnvironmentVariable('Path', [Environment]::GetEnvironmentVariable('Path','User') + ';' + "$HOME\.buddy\bin", 'User')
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

## Keys and the model router

```powershell
buddy keys add groq --label groq1 --note "daily chat"   # paste the key; input is hidden
buddy keys add gemini --label gem1
buddy keys add tavily
buddy keys list        # labels, status, tokens used today (never the secrets)
buddy keys test        # one tiny real request per key
buddy keys remove groq groq1
buddy privacy on|off   # on = everything stays on the local model
```

Keys are stored in Windows Credential Manager (service `buddy-agent`). The router in
`~/.buddy/config.toml` decides which model handles which task:

| task | default route |
|---|---|
| chat | groq (gpt-oss-120b) → gemini (flash-latest) → ollama |
| quick | groq-fast → ollama |
| long (or chat over 30k chars) | gemini → groq → ollama |
| classify | ollama → groq-fast |
| private | ollama |

Within a provider, the least-used key goes first. A rate-limited key (429) cools down
and the next key is tried; a rejected key (401/403) is disabled. When a provider hits
its daily token budget (`[budgets]`) it is skipped. Ollama is always the last resort.

## Memory, projects and files

```powershell
buddy memory                                  # everything Buddy knows; nothing hidden
buddy memory add goal "Win a hackathon before March"
buddy memory add skill "Python, React, FastAPI"
buddy memory edit 3 "new text"   /   buddy memory remove 3
buddy projects --scan                         # dashboard of every git repo
buddy projects show Helm                      # commits, branches, uncommitted, TODOs
ollama pull nomic-embed-text                  # once, for search by meaning
buddy files index                             # only changed files after the first run
buddy files search "where is the auth code"
```

In chat, `remember that ...` saves a note, naming a project ("what's left in Helm?") reads
that repo, and "where/which file" questions search your files. File contents keep the
request on the local model unless `[files] allow_cloud_snippets = true`. When a chat ends,
Buddy stores a 2–3 sentence note instead of the transcript. Projects and files re-index
every `reindex_hours` (default 6).

Buddy reads only the `[files] roots` folders and always skips `.ssh`, `.env`, keys,
certificates, password stores, browser profiles, `AppData`, `node_modules` and `.git`.
Text is redacted before it is stored.

## Connectors

```powershell
buddy brief                 # today's events, tasks, important mail, LeetCode, GitHub
buddy github                # repos, CI, stale branches, open PRs, review requests
buddy leetcode              # streak, weak topics, suggested next problem
buddy google login          # one-time browser sign-in for Gmail, Calendar, Tasks
buddy mail                  # important unread; or: buddy mail "hackathon newer_than:7d"
buddy calendar --days 7
buddy tasks
```

Setup: put your LeetCode username under `[leetcode]` in `~/.buddy/config.toml`; add a
GitHub token with `buddy keys add github`; save the Google OAuth client (Desktop app) as
`~/.buddy/credentials.json`, then `buddy google login`. The Google refresh token is stored
in Windows Credential Manager. While the OAuth app is in Testing, Google expires the
sign-in after 7 days; Buddy tells you to run `buddy google login` again.

Chat pulls in only the connector a question is about ("any important emails?", "is my CI
green?", "what's on my calendar tomorrow?"). Mail stays on the local model. Results are
cached for `[connectors] cache_minutes`. Writing to Gmail (drafts only), Calendar and
Tasks exists in code but runs only after you approve a card (Phase 5).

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
2. ✅ Router and keys: Groq, Gemini, key pool, usage budgets
3. ✅ Memory and files: profile, repo scanner, file search
4. ✅ Connectors: GitHub and LeetCode, then Gmail and Calendar
5. Scout and approvals: hackathon flow and the Inbox
6. Robot and voice: floating animated robot, push-to-talk with faster-whisper
7. Polish: demo mode, architecture diagram, one-command install

## Tests

```powershell
pytest -q
```
