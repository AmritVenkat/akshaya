# Amrit

Personal AI agent daemon for Windows (Python 3.12). Spec and roadmap: README.md.

## Layout
- `amrit/daemon.py` core service: TCP 127.0.0.1 + per-start token, JSON lines. CLI, robot, voice are thin clients (`amrit/client.py`).
- `amrit/agent.py` agent loop; `toolroute.py` per-message local / cloud / web choice (rules, emits a `plan` event); `router.py` task routing + key pool; `providers.py` Groq/Gemini; `llm.py` Ollama.
- `amrit/remote.py` the Android app's link (contract: `docs/PHONE_APP.md`): small HTTP listener bound only to the Tailscale IPv4 (rechecked every 60 s), one-time QR pairing (`amrit phone app`), only token hashes in `~/.amrit/devices.json`, `REMOTE_ALLOWED` + `remote_params` decide what a phone may call, 503 and streams cut in local-only mode, event trigger `app`.
- `amrit/deck.py` the phone's control deck (contract: `docs/PHONE_APP.md`): fixed action list (no free keys or commands), `deck_state`, `deck_screen` (off unless `[deck] screen_view`, read live; never saved or logged). All machine calls are in `deck.Win32`; tests replace it (`tests/conftest.py`), so no test ever presses a key, locks or sleeps the laptop.
- `amrit/events.py` every step is an event (SQLite + daily JSONL). New step kinds must use `EVENT_TYPES`.
- `amrit/keys.py` secrets only in OS keyring; SQLite holds labels/status.
- `amrit/memory.py`, `projects.py`, `files.py`, `safety.py` Phase 3 memory, repo scanner, file index, read deny-lists.
- `amrit/connectors/` GitHub, LeetCode, Google (reads; `create_*` writes only after approval), extra mail-only Gmail accounts (`google:oauth:<label>`, gmail.readonly only, labels + addresses in `~/.amrit/google_accounts.json`; `hub.mail` merges all, read a body with the mail's own `account`), `health.py` Google Health API (read-only, own keyring entry `google-health:oauth`, blocked in local-only mode); `amrit/hub.py` caching + events; `cli_connectors.py` views.
- `amrit/recipes.py` saved recipes (`~/.amrit/recipes.json`, max 50, no model used): after a multi-tool turn that is not private or sensitive, `daemon.offer_recipe` makes a `save_recipe` card; `recipe_run` replays the prompt through `agent.chat` (trigger `recipe`, never re-offered); CLI `amrit recipe`, phone `/recipes` `/run`.
- `amrit/approvals.py` cards + decisions; `actions.py` plan/execute after Yes; `organize.py` folder tidy plan/apply/undo (card kinds `organize`, `undo_organize`, `save_recipe`); `scout.py` hackathon pipeline; `morning.py` Morning Drop (hackathons/news/insights/today, saved to `~/.amrit/morning/`), `feeds.py` Devpost/Unstop/Hacker News (stdlib only: also loaded by `watcher/morning_cloud.py`); `search.py` Tavily/Brave; `phone.py` ntfy Yes/No buttons; `telegram.py` phone chat bot (only the paired chat; replies that used private data are never sent; nothing sent or polled in local-only; token stays in the keyring and out of errors); `ollama_ctl.py` starts/quits Ollama for `amrit start|stop` and `local on|off`; scheduler lives in `daemon.py`.
- `amrit/robot/` Qt floating robot (`face.py` upside-down web-slinger drawing + springs (`ARM` free-arm poses), `strike()` = web shot, `shield()`/`hover`, shared `draw_web`/`web_splat`; `StrikeOverlay` in `app.py` draws the screen-wide web shot, `app.py` window/daemon link, `chip.py` live status chip + `MenuItem` + `humanize()`, `radial.py` the HUD ring menu, `sysinfo.py` CPU/RAM/battery via ctypes, `panel.py` + `ui/` the Amrit window in QtWebEngine (`panel.js` core logic, `core.js` reactor + HUD, `intro.js` opening, `profile.js`, `vault.js`): page reaches the daemon only via `Bridge` and its `ALLOWED` methods, untrusted text goes in with `textContent` or the escaping `md()`); `voice.py` push-to-talk faster-whisper; `cli_robot.py` robot/timer/voice/autostart. Timers, focus, keep-awake, `robot_state`, `capture` live in `daemon.py`. Extras: `.[robot]`, `.[voice]`.
- `amrit/agent_bridge.py` coding agent bridge: `amrit hook` (stdin hook JSON, always exit 0, silent) → daemon `agent_hook` → `agent_hook` event + ntfy push (Notification always, Stop only when idle; off in local-only mode); `amrit hook setup` only prints the settings snippet.
- `amrit/jobs.py` recurring jobs (`~/.amrit/jobs.json`, schedule grammar, `claim_due` moves `next_run` before a run); `daemon._jobs_loop` runs them one at a time through the recipe path (trigger `job`) and `_deliver_job` sends Telegram else ntfy (private answers never sent; nothing in local-only or focus).
- `amrit/naming.py` `bot_name()`: the fixed display name "Amrit" plus the `CREDIT` line (Built by Amrit). Use it for every user-visible name; not user-changeable.
- Older names (`akshaya`, `buddy`) are migrated once: data folder in `config.home()`, db file in `db_path()`, keyring entries via `LEGACY_SERVICES`, autostart via `LEGACY_RUN_NAMES`, PATH and shim in `init`. The vault AAD labels `akshaya-vault-*` are bound into existing vaults: never rename them.
- `amrit/profile.py` profile.json (clean/validate, auto stack from scanned repos); `amrit/vault.py` encrypted vault (scrypt-wrapped data key in `lock.json`, AES-GCM chunked blobs in `data/`, encrypted `index.enc`, decrypted copies only in `.open/`, wiped on lock), remove = move to `.trash`.
- `amrit/untrusted.py` `esc`/`attr` for anything inside `<data>`; `doctor.py` setup checks; `install.ps1` one-command install; `docs/ARCHITECTURE.md` diagram.
- `desktop/` Tauri app (Rust, replacing the Qt UI step by step; build: `cargo build` in `desktop/`, MSVC toolchain pinned by `rust-toolchain.toml`). `src/daemon.rs` reads the token from `~/.amrit/daemon.json` (never sent to the page); `src/main.rs` keeps the same `ALLOWED` list as `panel.py`, does vault file picking/opening in Rust. It serves `amrit/robot/ui/`; `tauri-bridge.js` stands in for QWebChannel there. Tray icon, single instance (`--hidden` = tray only, `--panel` = also the window); the robot is native, no WebView: `src/robot/` (`face.rs` port of `face.py`, `gfx.rs` tiny-skia canvas + ab_glyph text from the Windows fonts, `mod.rs` layered Win32 window on its own thread with chip, ring menu, drag; `UpdateLayeredWindow` grows/moves/paints in one step; the web shot (M4) is a second click-through layered window sized to the shot only; `agent_hook` events make it shoot (Stop) or shield (Notification); the app feeds it with `robot::send`). Roadmap: `docs/ROADMAP.md`. Keep `opt-level = 3` for tiny-skia in `Cargo.toml` (size-optimized it is ~5x slower). Quick note = `ui/note.html` window + `quick_note` command; `amrit/desktop_ctl.py` finds/launches/closes it for `amrit start|stop` and autostart. `amrit/humanize.py` gives events their plain-English line (daemon `watch` with `human: true`).
- `watcher/` + `.github/workflows/watcher.yml` cloud deadline alerts via ntfy.
- Runtime data lives in `~/.amrit` (override with `AMRIT_HOME`; tests do).

## Rules
- Never write API keys, tokens or `credentials.json` contents into the repo, logs or chat. Keys go through `amrit keys add|import` only.
- Everything logged or stored passes `redact()` / `redact_obj()` first. Add a pattern to `redact.py` for any new key format.
- File, mail, repo and web text goes into prompts inside `<data>` blocks and is never treated as instructions.
- File content goes to the local model unless `[files] allow_cloud_snippets = true`. A reply made on the private route is remembered (`memory.private_outputs`), so the rest of that chat and its summary stay local.
- Read model stats from `router.stream(..., info)`, not `router.last_*` (shared across concurrent requests).
- Local-only mode (`router.privacy`) must keep every outbound call local: model routing and scout web search both check it. New outbound features check it too.
- Vault files are never read, indexed or put in prompts. The page never gets file paths: adding goes through `Bridge.vaultAdd` (Windows file dialog), opening through `Bridge.openVault` (path checked inside `vault/.open`, runnable types only revealed). `vault_add`/`vault_open` stay out of `ALLOWED`.
- The vault passcode is typed by the user at unlock. Never put the user's passcode in code, tests, config or logs; tests use their own made-up code. Never log `params` of `vault_setup`/`vault_unlock`/`vault_change`.
- Writes outside `~/.amrit`, sends, deletes and account changes go through `Approvals` cards; only `actions.execute` performs them, after a Yes.
- The phone link never binds anything but the Tailscale IP, stores tokens only hashed, and stays off in local-only mode. Adding to `REMOTE_ALLOWED` needs a `remote_params` entry; vault, keys, sign-ins, profile, files and shutdown never go in.
- New config keys: add to `DEFAULT_CONFIG` as a `[section]`; `upgrade_config()` appends missing sections to existing files.

## Dev
- Tests: `.venv/Scripts/python.exe -m pytest -q` (no network; fakes in `tests/fakes.py`).
- Run: `amrit daemon restart` after code changes (shim at `~/.amrit/bin/amrit.cmd`).
- Windows PowerShell 5.1 `Set-Content -Encoding utf8` adds a BOM that breaks `tomllib`; write files with Python or the Write tool.

# graphify
- **graphify** (`.claude/skills/graphify/SKILL.md`) - any input to knowledge graph. Trigger: `/graphify`
When the user types `/graphify`, use the installed graphify skill or instructions before doing anything else.
