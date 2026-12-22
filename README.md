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
akshaya start             # daemon + robot + Ollama; `akshaya stop` closes all three
```

`akshaya start` starts Ollama only while the local model is on (`akshaya local on|off`):
with it off, nothing local runs and Ollama uses no RAM.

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

**The tool router.** For each chat message Akshaya picks one of three: the local model
(local-only mode, your files or accounts in the question, or you start with `local:`), a web
search first (news, latest, prices, weather, scores, a recent year, "search the web", or you
start with `web:`), or a cloud model (the fast one for short questions, the strong one for
code, explanations and plans). No extra model call: it is plain rules, and the choice and its
reason show in Activity. Web search uses your Tavily/Brave keys; results go into the prompt as
data with their URLs. Turn it off with `[tools] web_search = false`.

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

Akshaya also **learns on its own**: when a chat ends it picks up to 5 lasting facts from what
*you* said (who you are, goals, skills, likes, routines; never passwords, numbers or text
quoted from files, mail or the web), on the local model, and skips near-duplicates. They show
as "learned" in `akshaya memory`; remove any with `akshaya memory remove <id>`, or turn it off
with `[memory] learn = false`. Chats that used your files or accounts are not learned from.

In chat, `remember that ...` saves a note, naming a project ("what's left in Helm?") reads
that repo, and "where/which file" questions search your files. File contents keep the
request on the local model unless `[files] allow_cloud_snippets = true`. When a chat ends,
Akshaya stores a 2–3 sentence note instead of the transcript. Projects and files re-index
every `reindex_hours` (default 6).

Akshaya reads only the `[files] roots` folders and always skips `.ssh`, `.env`, keys,
certificates, password stores, browser profiles, `AppData`, `node_modules` and `.git`.
Text is redacted before it is stored.

**Finding and tidying files.** "find my OS notes" matches file names as well as contents,
so `OS unit 3 notes.pdf` turns up even if the PDF has no text. "organize my Downloads" (or
Desktop, Documents, Pictures…) shows a preview of every move: loose files go into PDFs,
Images, Documents, Spreadsheets, Slides, Archives, Installers, Code, Audio, Video, Fonts or
Other. Nothing moves until you say Yes on the card (window, `akshaya inbox` or phone). Only
the top level of a folder inside your home is touched; files still downloading (changed in
the last 2 minutes), shortcuts and secret-looking files are left alone; a file that changed
after the preview is skipped; nothing is overwritten. Each run writes an undo log to
`.akshaya\undo\`, and "undo the last organize" makes a card that puts everything back.

## Connectors

```powershell
akshaya brief                 # today's events, tasks, important mail, LeetCode, GitHub
akshaya github                # repos, CI, stale branches, open PRs, review requests
akshaya leetcode              # streak, weak topics, suggested next problem
akshaya google login          # one-time browser sign-in for Gmail, Calendar, Tasks
akshaya health                # steps, sleep, resting heart rate (Google Health API)
akshaya health login          # separate one-time sign-in, read-only fitness scopes
akshaya mail                  # important unread; or: akshaya mail "hackathon newer_than:7d"
akshaya calendar --days 7
akshaya tasks
```

Setup: put your LeetCode username under `[leetcode]` in `~/.akshaya/config.toml`; add a
GitHub token with `akshaya keys add github`; save the Google OAuth client (Desktop app) as
`~/.akshaya/credentials.json`, then `akshaya google login`. The Google refresh token is stored
in Windows Credential Manager. While the OAuth app is in Testing, Google expires the
sign-in after 7 days; Akshaya tells you to run `akshaya google login` again.

**Fitness (Google Health API).** One-time setup: in Google Cloud (same project as Gmail)
enable **Google Health API**, add these scopes on the consent screen's Data access page,
and keep yourself as a test user:
`googlehealth.activity_and_fitness.readonly`, `googlehealth.sleep.readonly`,
`googlehealth.health_metrics_and_measurements.readonly`. Sign in once to the **Google Health**
app on your phone (otherwise the API says ACCOUNT_NOT_LINKED), then run
`akshaya health login`. It is a separate sign-in from Gmail, read-only, stored in Windows
Credential Manager. Ask "how did I sleep?" or "steps this week?": fitness answers stay on the
local model, and local-only mode blocks the calls.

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

### Your bot's name

Profile → Edit profile → **Your bot's name**. It can be 1 to 24 letters, digits, spaces,
. ' or -. The new name shows right away in chat replies, the window and intro, the robot's
menu and tooltip, phone pushes and the CLI. Leave it empty to go back to Akshaya. The
`akshaya` command and the `~/.akshaya` folder keep their names so nothing breaks.

### Morning drop

One push every morning at 8 (`[morning] hour`):
- 🏆 **Hackathons:** open, software-only ones from Devpost and Unstop (their free public
  APIs). They are ranked by how many people joined, the prize, and online first. The top 3
  new ones become Inbox cards with Yes/No buttons. Hackathons you said Yes to get a countdown.
- 📰 **Tech news:** Hacker News top stories from the last day. A fast cloud model picks the
  ones that match `news_topics` and says why each matters. If it gives a link that wasn't in
  the feed, the raw list is used instead.
- 💡 **Insights:** plain rules on your own data, made on this laptop: LeetCode streak and a
  suggested problem, repos with no commits for a while, failing CI, overdue tasks, busy days
  ahead, old Inbox cards, a drop in steps, deadlines within a week.
- 📅 **Today:** events, tasks due, cards waiting.

If the laptop was off or asleep at 8, the drop is sent when it next wakes, marked as missed.
If it is still off at 8:30, the cloud watcher sends the hackathons and news part instead.
The laptop then sends only insights and today. Each side checks today's ntfy messages
(tags `morning` / `morning-cloud`), so you never get two drops.

`akshaya morning` shows today's drop. `--force` rebuilds it; `--push` also sends it.
In chat, "good morning" or "my morning drop" shows it, and the window shows it at the top of
Forecast. In local-only mode only insights and today are made: nothing public is fetched.

Schedule (`[schedule]`, hour of day, -1 = off): morning drop at `[morning] hour`, scout at 9,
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

The robot is called **Akshaya** (the name shows on the robot, the window, the menu, phone alerts and in chat; the command and folder are still `akshaya`). Akshaya is a masked web-slinger hanging upside down from its silk thread: boots together round the thread, knees out, one hand gripping the line and the other hanging free, in a crimson and graphite webbed suit with big lens eyes and its own hex-web emblem. Every light takes the mood colour. An original design, not any film's character. When it starts, it shoots a line of web. Click it and the menu fans out as a ring of HUD buttons (no dropdown): Open Akshaya, Chat, Inbox, Forecast, Profile, Vault, Activity, Access, Hide, Quit on the outer ring, Focus, Talk, Quick note and Local only on the inner one. Arrow keys and Enter work too. Drag it anywhere and it remembers the spot. It is only a face for the daemon, so closing it stops
nothing.

**While it works you can see it.** Thinking draws silk strands in that quiver round it;
working spins a ring of silk fast while its legs tap. A small chip
next to it says the current step in plain words with a seconds counter ("Searching the web:
hackathons India · 4s", "Writing the answer"). It turns into "Done" and fades out when the
work ends, it raises a front leg and shoots a strand of web up the screen, where it sticks with a
splat (turn the screen-wide shot off with `[robot] lightning = false`). Click the chip to see every step.

**The Akshaya window** is a black HUD that replaces reading output in a terminal (`akshaya
robot`, then any menu item). It opens with a short title sequence (a spider drops on its thread and bounces, its eyes
light up, it shoots web to the edges, a web spins out, AKSHAYA drops in; click or any key
skips it). Tabs sit in a dock along the bottom:

| Tab | What it shows |
|---|---|
| Core | Akshaya's reactor: a sphere of sparks that turns slowly on standby, with silk strands quivering onto it while thinking, hung in a slowly turning web, spins with an electric belt while working, ripples while answering, turns gold when something needs you. Around it: CPU, memory and battery, link status, today at a glance, live activity, and an Ask box |
| Activity | Every step Akshaya takes, live, grouped by request; "Problems" shows only failures |
| Chat | Streaming answers with formatting; says when an answer stayed on this laptop |
| Inbox | Hackathon and task cards with fit score, deadline, what Yes will do, Yes / No |
| Forecast | Calendar, tasks, important mail, LeetCode streak and pick, GitHub CI and PRs |
| Profile | Your tech stack (found automatically in your git repos, plus anything you add), skills with levels, certificates, education, experience, links, repo projects and your resume. Certificates, marksheets and the resume link to files in your Vault |
| Vault | Your personal files: marksheets, certificates, resume, ID scans, anything. Add with the Windows file picker, sort into folders, star, tag, search, open with one click. Encrypted with your passcode in `.akshaya\vault` on this laptop |
| Access | What Akshaya can reach: AI models and key labels, Google permissions in plain words (with Disconnect), GitHub, LeetCode, web search, phone, which folders he may read |

The page only talks to the daemon through a fixed list of read and decide methods; links
open in your normal browser, and nothing from the web is loaded into the window.

**Profile and Vault stay on this laptop.** `profile.json` and `vault\` live in your `.akshaya`
folder. Akshaya never reads vault files and no AI model can reach them (the file indexer skips
`.akshaya`).

**The vault is locked.** The first time you open it you choose a passcode (4+ characters). It
is never saved anywhere: it is turned into a key with scrypt, and that key unlocks a random
256-bit file key. Every file, and the list of names and tags, is encrypted with AES-256-GCM,
so a changed or cut-short file is refused instead of opened. The key stays only in the
daemon's memory while unlocked; Lock, 10 minutes without use (`[vault] auto_lock_minutes`) or
a daemon restart drops it. After 5 wrong tries each new try has to wait, from 30 s up to
15 min. Open decrypts a temporary copy into `vault\.open\` for your normal program, and that
folder is emptied on every lock. Remove moves the still-encrypted file to `vault\.trash`.
Programs and scripts are never run. **There is no reset: forget the passcode and the files
are gone.** Files left by the old unencrypted vault are encrypted and moved in when you set the
passcode. `.akshaya` is not backed up for you: copy `vault\` (it is encrypted) to OneDrive or
a USB drive now and then.

His mood comes from the daemon: **idle** (blinks, glances around), **listening**,
**thinking** / **working** (silk strands drawn in / a ring of silk spun fast, legs tapping),
**needs you** (gold eyes, badge = cards waiting), **happy** (front legs wave, a hop), **worried**
(something due within a day or an error), **asleep** (night hours, focus mode, or daemon
off; it hangs from a thread with legs tucked). A gold hex **shield** pulses when it asks before
acting or a No is kept; hover over it and it dangles on a thread while a ball of web orbits; idle,
its eyes glint now and then. Motion uses
damped springs so moods blend without jumps; with Windows "Show animations" off it keeps
still and shows moods by color and face only (no web shots, glints or orb). It redraws at 30 fps while moving and drops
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

The same workflow sends the **cloud morning drop** (hackathons + news, no private data)
between 8:30 and 11:00 local time if the laptop hasn't sent one. Set the repo variables
`MORNING_TZ` (default `+05:30`) and `MORNING_HOUR` (default `8`) if yours differ. To test it,
run the workflow with *Send the cloud morning drop now* ticked.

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
