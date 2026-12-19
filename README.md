# Akshaya

A personal AI agent that runs on your laptop as a background service. It knows your
projects, goals and schedule, checks your mail, GitHub, LeetCode and the web, and asks
**yes or no** before changing anything. Every step it takes is logged and visible live.

> **Status: v1.0, all 7 phases done.** Daemon, live event log, chat, key pool and model
> router, memory, projects, file search, GitHub / LeetCode / Gmail / Calendar / Tasks,
> hackathon scout, Yes/No inbox, phone alerts and buttons, cloud watcher, floating robot,
> push-to-talk voice, focus timers and `akshaya doctor`.

![Akshaya's moods](docs/robot-moods.png)

## Quick start

```powershell
git clone https://github.com/AmritVenkat/akshaya; cd akshaya
powershell -ExecutionPolicy Bypass -File .\install.ps1
akshaya keys add groq      # paste a free key from console.groq.com (hidden input)
akshaya robot
```

`install.ps1` makes the venv, installs Akshaya with the robot and voice extras, pulls the
local models, runs `akshaya init`, puts `akshaya` on your PATH, starts the daemon and runs
`akshaya doctor`, which lists anything left to set up with the exact fix.

## 5-minute demo

1. `akshaya watch` in a second terminal: every step shows up live.
2. `akshaya chat` → "what's left in my projects?" (local model, your repos never leave the laptop).
3. `akshaya leetcode` → streak, weak topics, today's suggested problem.
4. `akshaya scout --dry-run` → hackathons ranked for you, nothing created.
5. `akshaya inbox` → answer a card with `d` (dry run), then `y`.
6. `akshaya timer 1 "demo"` → the robot shows the countdown, sleeps through focus, hops when done.
7. Hold **Ctrl+Alt+Space**: "what's on my plate today?" → answer in the robot's bubble.

## Architecture

Full diagram and the rules the code enforces: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

```
 CLI · robot · voice · phone ──► daemon (127.0.0.1 + token)
                                   ├─ agent ─► router ─► Groq / Gemini / Ollama
                                   ├─ scout · scheduler · timers
                                   ├─ approvals ─► actions (only after Yes)
                                   ├─ hub ─► GitHub · LeetCode · Google
                                   └─ events ─► SQLite + JSONL ─► akshaya watch / robot
 GitHub Actions watcher (every 30 min) ─► ntfy ─► phone
```

Runtime data lives in `~/.akshaya` (never in this repo):

| Path | What |
|---|---|
| `~/.akshaya/config.toml` | settings (no keys, ever) |
| `~/.akshaya/akshaya.sqlite3` | events, runs, keys (labels only), memory, projects, file index, cards, focus sessions |
| `~/.akshaya/logs/YYYY-MM-DD.jsonl` | the same events as plain text |
| `~/.akshaya/daemon.json` | running daemon's port and auth token (owner-only) |
| `~/.akshaya/notes/` | hackathon notes written after a Yes |
| `~/.akshaya/robot.json` | where you parked the robot |

## Setup (Windows)

Needs Python 3.11+, Git and [Ollama](https://ollama.com).

```powershell
cd ~\Akshaya
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
ollama pull llama3.2:3b
akshaya init
akshaya daemon start
```

To run `akshaya` from any folder without activating the venv, `akshaya init` creates
`~/.akshaya/bin/akshaya.cmd`. Add that folder to your user PATH once, then open a new terminal:

```powershell
[Environment]::SetEnvironmentVariable('Path', [Environment]::GetEnvironmentVariable('Path','User') + ';' + "$HOME\.akshaya\bin", 'User')
```

## Use it

```powershell
akshaya chat                       # talk to Akshaya; tool calls show inline as dim lines
akshaya watch                      # live color feed; run it in a second terminal
akshaya log --since today          # history
akshaya log --type model_call      # only model calls
akshaya log --run 42               # replay everything one request did
akshaya usage --since 7d           # tokens per provider and key
akshaya daemon status|stop|restart
akshaya notify test                # push to your phone
```

Inside chat: `/verbose quiet|normal|debug`, `/clear`, `/quit`.

## Keys and the model router

```powershell
akshaya keys add groq --label groq1 --note "daily chat"   # paste the key; input is hidden
akshaya keys add gemini --label gem1
akshaya keys add tavily
akshaya keys list        # labels, status, tokens used today (never the secrets)
akshaya keys test        # one tiny real request per key
akshaya keys remove groq groq1
akshaya privacy on|off   # on = everything stays on the local model
```

Keys are stored in Windows Credential Manager (service `akshaya-agent`). The router in
`~/.akshaya/config.toml` decides which model handles which task:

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
akshaya memory                                  # everything Akshaya knows; nothing hidden
akshaya memory add goal "Win a hackathon before March"
akshaya memory add skill "Python, React, FastAPI"
akshaya memory edit 3 "new text"   /   akshaya memory remove 3
akshaya projects --scan                         # dashboard of every git repo
akshaya projects show Helm                      # commits, branches, uncommitted, TODOs
ollama pull nomic-embed-text                  # once, for search by meaning
akshaya files index                             # only changed files after the first run
akshaya files search "where is the auth code"
```

In chat, `remember that ...` saves a note, naming a project ("what's left in Helm?") reads
that repo, and "where/which file" questions search your files. File contents keep the
request on the local model unless `[files] allow_cloud_snippets = true`. When a chat ends,
Akshaya stores a 2–3 sentence note instead of the transcript. Projects and files re-index
every `reindex_hours` (default 6).

Akshaya reads only the `[files] roots` folders and always skips `.ssh`, `.env`, keys,
certificates, password stores, browser profiles, `AppData`, `node_modules` and `.git`.
Text is redacted before it is stored.

## Connectors

```powershell
akshaya brief                 # today's events, tasks, important mail, LeetCode, GitHub
akshaya github                # repos, CI, stale branches, open PRs, review requests
akshaya leetcode              # streak, weak topics, suggested next problem
akshaya google login          # one-time browser sign-in for Gmail, Calendar, Tasks
akshaya mail                  # important unread; or: akshaya mail "hackathon newer_than:7d"
akshaya calendar --days 7
akshaya tasks
```

Setup: put your LeetCode username under `[leetcode]` in `~/.akshaya/config.toml`; add a
GitHub token with `akshaya keys add github`; save the Google OAuth client (Desktop app) as
`~/.akshaya/credentials.json`, then `akshaya google login`. The Google refresh token is stored
in Windows Credential Manager. While the OAuth app is in Testing, Google expires the
sign-in after 7 days; Akshaya tells you to run `akshaya google login` again.

Chat pulls in only the connector a question is about ("any important emails?", "is my CI
green?", "what's on my calendar tomorrow?"). Mail stays on the local model. Results are
cached for `[connectors] cache_minutes`. Writing to Gmail (drafts only), Calendar and
Tasks exists in code but runs only after you approve a card (Phase 5).

## Hackathon scout and the Yes/No inbox

```powershell
akshaya scout --dry-run      # search Gmail + web, rank, show picks, make no cards
akshaya scout                # same, and turn the best into cards
akshaya inbox                # go through cards: y / n / s(kip) / d(ry run) / q
akshaya inbox yes 3          # or answer one directly; --dry-run shows what Yes would do
akshaya inbox --all          # history
```

How it works: Gmail (`hackathon newer_than:14d`, local model only) and Tavily/Brave web
searches find candidates; a model extracts name, deadline, theme and link; plain code drops
expired, duplicate and already-seen ones; a cheap model scores fit 0-10 against your
memory, project stacks and past Yes/No. Cards at or above `[scout] min_score` land in the
inbox. **Yes** creates a Google Task, an all-day Calendar event with reminders a week and a
day before, and a note with the link and a starter idea in `~/.akshaya/notes/hackathons/`.
**No** is remembered so it never comes back. Each step is logged; if Google is not
connected the note is still written and the card ends as `partial`.

In chat, "remind me to …", "add a task …" or "put … on my calendar" make a card instead of
writing anything.

Schedule (`[schedule]`, hour of day, -1 = off): morning brief push at 8, scout at 9,
evening check-in at 21 (LeetCode streak at risk, tasks due, cards waiting). With
`phone_approvals = true` each new card arrives on your phone with ✅ Yes / ❌ No buttons.
The button posts to `<topic>-reply`; the daemon polls it and acts only when the card's
random nonce matches.

## The robot and voice

```powershell
pip install -e ".[robot,voice]"   # once: Qt, faster-whisper, mic + hotkeys
akshaya robot                        # Akshaya appears bottom right (starts the daemon if needed)
akshaya autostart on                 # daemon + robot start when you sign in
akshaya timer 25 "DBMS assignment"   # focus timer; stop / status; --no-focus keeps notifications
akshaya voice test                   # 5 s mic check: shows what Whisper heard
```

The robot is called **Akshaya** (the name shows on the robot, the window, the menu, phone alerts and in chat; the command and folder are still `akshaya`). Akshaya is a storm android: a faceted gunmetal helmet with a crest gem and swept chrome blade fins, a black glass visor with slanted light-slit eyes, an armoured chest with a glowing core, hover jets and a turning halo of light. Every edge light takes the mood colour. A rune-marked war hammer floats beside it (inspired by Thor of Norse myth; an original drawing, not any film's character or hammer). When it starts, lightning lands on the hammer. Click it and the menu fans out as a ring of HUD buttons (no dropdown): Open Akshaya, Chat, Inbox, Forecast, Profile, Vault, Activity, Access, Hide, Quit on the outer ring, Focus, Talk, Quick note and Local only on the inner one. Arrow keys and Enter work too. Drag it anywhere and it remembers the spot. It is only a face for the daemon, so closing it stops
nothing.

**While he works you can see it.** Thinking charges him up (energy streaks pull in, arcs
crackle round a storm ring); working spins the ring fast with lightning racing along it. His
eyes scan, and a small chip
next to him says the current step in plain words with a seconds counter ("Searching the web:
hackathons India · 4s", "Writing the answer"). It turns into "Done" and fades out when the
work ends, he lifts the hammer and a lightning bolt strikes it, arcing into his helmet (and
down the screen, briefly; turn that off with `[robot] lightning = false`). Click the chip to see every step.

**The Akshaya window** is a black HUD that replaces reading output in a terminal (`akshaya
robot`, then any menu item). It opens with a short title sequence (thunder, a bolt, the
hammer lands with a shockwave and sparks, runes draw in, AKSHAYA forges in; click or any key
skips it). Tabs sit in a dock along the bottom:

| Tab | What it shows |
|---|---|
| Core | Akshaya's reactor: a sphere of sparks that turns slowly on standby, pulls in with lightning arcs while thinking, spins with an electric belt while working, ripples while answering, turns gold when something needs you. Around it: CPU, memory and battery, link status, today at a glance, live activity, and an Ask box |
| Activity | Every step Akshaya takes, live, grouped by request; "Problems" shows only failures |
| Chat | Streaming answers with formatting; says when an answer stayed on this laptop |
| Inbox | Hackathon and task cards with fit score, deadline, what Yes will do, Yes / No |
| Forecast | Calendar, tasks, important mail, LeetCode streak and pick, GitHub CI and PRs |
| Profile | Your tech stack (found automatically in your git repos, plus anything you add), skills with levels, certificates, education, experience, links, repo projects and your resume. Certificates, marksheets and the resume link to files in your Vault |
| Vault | Your personal files: marksheets, certificates, resume, ID scans, anything. Add with the Windows file picker, sort into folders, star, tag, search, open with one click. Stored only in `.akshaya\vault` on this laptop |
| Access | What Akshaya can reach: AI models and key labels, Google permissions in plain words (with Disconnect), GitHub, LeetCode, web search, phone, which folders he may read |

The page only talks to the daemon through a fixed list of read and decide methods; links
open in your normal browser, and nothing from the web is loaded into the window.

**Profile and Vault stay on this laptop.** `profile.json` and `vault\` live in your `.akshaya`
folder. Akshaya never reads vault files and no AI model can reach them (the file indexer skips
`.akshaya`). Files are only added through the Windows file picker; Remove moves a file to
`vault\.trash`, so you can get it back from Explorer. Programs and scripts in the vault are
shown in Explorer instead of being run. `.akshaya` is not backed up for you: copy `vault\`
to OneDrive or a USB drive now and then.

His mood comes from the daemon: **idle** (blinks, glances around), **listening**,
**thinking** / **working** (thunder charge / spinning storm ring, scanning eyes), **needs
you** (gold eyes, badge = cards waiting), **happy** (wings flare, a hop), **worried**
(something due within a day or an error), **asleep** (night hours, focus mode, or daemon
off). A gold hex **shield** pulses when he asks before acting or a No is kept; hover over him
and an energy orb circles him; idle, his eyes throw a small spark now and then. Motion uses
damped springs so moods blend without jumps; with Windows "Show animations" off he keeps
still and shows moods by color and face only (no bolts, sparks or orb). He redraws at 30 fps while moving and drops
to 6-12 fps at rest.

**Local only** (menu or window switch) keeps everything on this laptop: chat uses the local
model, and the hackathon scout skips Tavily/Brave web search. The Access tab shows which.

Voice (`[voice]` in config): hold **Ctrl+Alt+Space**, speak, release: Akshaya answers in a
speech bubble. Hold **Ctrl+Alt+D** to dictate: the cleaned text is typed into whatever app
has focus. faster-whisper runs on this laptop (`base.en`, ~150 MB, downloaded once); audio
stays in memory and is never saved or uploaded. Filler words ("um", "uh", repeats) are
removed.

Quick capture: one line from the robot menu. `task: …` makes a task card, anything else
becomes a memory note.

Focus mode mutes Akshaya's own phone pushes (logged as muted) and puts the robot to sleep.
While plugged in, Akshaya keeps the laptop from sleeping so schedules run (the screen can
still turn off); on battery normal sleep returns. `[schedule] keep_awake_plugged = false`
turns this off.

## Phone alerts (ntfy)

1. Install **ntfy** from the Play Store.
2. Tap **+** and subscribe to a long random topic, e.g. `akshaya-7f3k9q2xw8`.
   Anyone who knows the name can read it, so make it unguessable.
3. Put the same name in `~/.akshaya/config.toml` under `[notify]` → `ntfy_topic`.
4. `akshaya daemon restart`, then `akshaya notify test`.

## Cloud watcher (GitHub Actions)

`.github/workflows/watcher.yml` runs every 30 minutes, reads `watcher/deadlines.json`
and pushes to your phone when a deadline is ~24 h or ~1 h away, or when the laptop has
been silent for 12 h. It works while the laptop sleeps.

1. Keep this repo **private** (deadlines.json holds your schedule).
2. Repo → Settings → Secrets and variables → Actions → **New repository secret**:
   `NTFY_TOPIC` = your topic.
3. Actions → *Akshaya cloud watcher* → **Run workflow** → tick *Send a test push*.

GitHub cron runs in UTC and can start a few minutes late. A run every 30 minutes uses
roughly 1,500 of the 2,000 free Actions minutes per month on a private repo.

## Safety

- Keys never go in files or chat. Phase 2 adds `akshaya keys add`, which stores them in
  Windows Credential Manager.
- A redaction pass strips API keys, tokens and passwords before any event is written.
- The daemon listens on 127.0.0.1 only and rejects requests without its per-start token.
- Text from files, mail and web pages is treated as data, never as instructions.
- Logs stay local and are pruned after `retention_days` (default 90).
- Sends, calendar/task writes and file writes outside `~/.akshaya` happen only after your Yes on
  a card. Gmail is drafts only: Akshaya never sends mail.
- There is no shell tool: the model cannot run commands on your laptop.
- CI runs `pip-audit` (known-vulnerable dependencies) and gitleaks (secrets anywhere in the git
  history) on every push.

## Roadmap

1. ✅ Foundation: daemon, event logger, `akshaya watch`, `akshaya chat` with a local model
2. ✅ Router and keys: Groq, Gemini, key pool, usage budgets
3. ✅ Memory and files: profile, repo scanner, file search
4. ✅ Connectors: GitHub and LeetCode, then Gmail and Calendar
5. ✅ Scout and approvals: hackathon flow and the Inbox
6. ✅ Robot and voice: floating animated robot, push-to-talk with faster-whisper
7. ✅ Polish: `install.ps1`, `akshaya doctor`, architecture diagram, code review fixes

## Tests

```powershell
pytest -q
```
