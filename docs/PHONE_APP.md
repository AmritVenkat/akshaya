# Amrit phone app: link protocol (v1)

The Android app talks to the Amrit daemon on the laptop over **Tailscale** (WireGuard, private,
nothing opened to the internet). The daemon's normal TCP port stays on 127.0.0.1; the phone
link is a second, small HTTP listener.

## Listener
- `amrit/remote.py`, started by the daemon when `[remote] enabled = true` and Tailscale is up.
- Binds **only** to the laptop's Tailscale IPv4 (100.64.0.0/10), found with `tailscale ip -4`
  (`C:\Program Files\Tailscale\tailscale.exe`). Port `[remote] port` (default 8765).
- Rejects any peer outside 100.64.0.0/10. Off (503) while local-only mode is on.
- Plain HTTP/1.1 inside the tailnet (WireGuard already encrypts). Bodies max 64 KB.
- 5 failed auths in a minute from one IP (bad token or bad pairing code): that IP is refused for
  10 minutes.
- One request per connection (`Connection: close`). A request body needs `Content-Length`;
  chunked requests are refused.
- Tailscale is rechecked every 60 s: the listener starts, stops or moves with it.

## Pairing
1. Laptop: `amrit phone app` (CLI) prints a QR code (terminal, via `segno`) plus the text.
   QR text: `amrit://pair?h=<tailscale-ip>&p=<port>&c=<code>&n=<laptop name>`
   `code` = 8 random base32 chars, one use, valid 10 minutes, 5 wrong tries cancels it.
   `n` is percent-encoded UTF-8. `h` must be a literal dotted IPv4 (the app refuses names).
2. Phone: `POST /v1/pair` `{"code": "...", "device": "Pixel 7"}`
   -> `200 {"token": "<43-char base64url>", "device_id": "d3", "name": "Amrit"}`
   The app treats 409 as too many devices, 429 as banned, 503 as local-only and any other
   non-200 as a wrong or expired code.
   Daemon stores only `sha256(token)` in `~/.amrit/devices.json` (owner-only).
   Errors: `401 {"error": "bad code"}` (wrong, expired, used or cancelled code),
   `409 {"error": "too many devices"}` (5 are paired), `400`, `429`, `503` as below.
3. `amrit phone devices` lists `{id, device, paired, last_seen}`; `amrit phone revoke <id>`.

## Calls
`POST /v1/call` with `Authorization: Bearer <token>` and body `{"method": str, "params": {}}`.
Response: `200`, `Content-Type: application/x-ndjson`, chunked; each line is one daemon
message exactly as on the local TCP protocol (`{"type": ...}`). The stream ends when the
daemon's handler finishes (for `chat`: after the `done` message). `watch` streams until the
phone disconnects.

Errors: `401 {"error": "unpaired"}` (bad/revoked token), `403 {"error": "method not allowed"}`,
`429 {"error": "too many tries"}` (banned IP), `503 {"error": "local-only"}`, `400` bad JSON or bad
params, `404`/`405` wrong path or verb, `413` body over 64 KB.

Errors inside a running call arrive as a `{"type": "error", "message": str}` line. A stream that is
cut (local-only turned on, device revoked) ends without the final chunk: treat it as an error.

### Methods the phone may call (REMOTE_ALLOWED)
`status`, `robot_state`, `brief`, `chat`, `chat_end`, `inbox` (pending cards), `decide`
`{id, yes}`, `recipe_list`, `recipe_run`, `job_list`, `job_pause`, `job_resume`, `job_run`,
`timer`, `morning` (read the saved drop), `watch` (with `human: true`), `log`.
Never: anything `vault_*`, keys, google/health login, profile writes, files, shutdown.
(These are the real names in `amrit/daemon.py`; the app uses whatever `GET /v1/methods` returns.)

Parameters the laptop enforces:
- `decide`: `id` and `yes`; `yes` must be a JSON boolean (else `400`).
- `morning`: only reads the saved drop; `data` is `null` when there is none yet today.
- `watch`: `human` is always on. `inbox`: `status` defaults to `pending`.
- Other unknown params are ignored.

`GET /v1/methods` (auth) -> `{"methods": [...], "name": "Amrit", "version": "..."}`

Every phone call is logged as an event with trigger `app` (params redacted, never logged for
chat text beyond the normal user_input event).

## App (Android, `android/`)
- Kotlin, one Activity with a WebView showing bundled `assets/www/` (the mobile UI), minSdk 26,
  targetSdk 35. No internet permission beyond what HTTP to the laptop needs.
- Network calls are made in Kotlin (not WebView fetch) by `AmritBridge`
  (`@JavascriptInterface`): it refuses any host outside 100.64.0.0/10, adds the token, streams
  NDJSON lines back to JS with `window.amrit.onLine(callId, lineJson)` / `onEnd(callId, error)`.
- Token stored with Android Keystore-backed encryption (androidx.security EncryptedSharedPreferences).
- Pair screen scans the QR with Google's code scanner (`play-services-code-scanner`, no camera
  permission) or accepts the pasted `amrit://pair?...` text.
- Screens: Home (animated robot, online / local-only / cards waiting, today's brief), Chat
  (streaming, safe markdown: text via textContent / escaping renderer), Inbox (cards with
  Yes / No), Recipes & Jobs (run, pause/resume), Settings (laptop, unpair).

## Control deck (v1.1)

Three new laptop methods, all in REMOTE_ALLOWED. They run on the laptop's interactive desktop
(the daemon runs in the user's session, so `SendInput`/`keybd_event` reach the foreground app).

### `deck` `{"action": str}` -> `{"type": "deck", "ok": true, "action": str}` or `{"type":"error"}`
Fixed allow-list, nothing else (no free keys, no commands, no paths):
| action | does |
|---|---|
| `play_pause`, `next_track`, `prev_track` | media keys |
| `vol_up`, `vol_down`, `mute` | volume keys (vol_* = 2 steps) |
| `slide_next`, `slide_prev` | Right / Left arrow to the foreground app (PowerPoint, PDF, Slides) |
| `slide_start`, `slide_end` | F5 / Esc |
| `lock` | LockWorkStation |
| `screen_off` | monitors off (SC_MONITORPOWER); any key or mouse wakes them |
| `sleep` | SetSuspendState (sleep). The link drops; the app shows "Laptop is asleep". Needs `"confirm": true` in params or returns error |
| `focus_25` | starts a 25-min focus timer (same as the robot menu) |
| `open_window` | opens the Amrit window on the laptop (desktop app `--panel`) |
Every action is logged (trigger `app`, action name only). Rate limit: 20 actions / 10 s.
`lock`, `screen_off` and the key actions are done before the reply. `sleep` replies first and
sleeps about 1 s later. A successful reply means the key was sent, not that an app reacted.

### `deck_state` `{}` -> one message
`{"type": "deck_state", "time": "15:42", "date": "Wed 24 Dec", "cpu": 23, "ram": {"used_gb": 9.1,
"total_gb": 15.6, "pct": 58}, "battery": {"pct": 74, "charging": true} | null,
"timer": {"label", "remaining_s", "focus"} | null, "pending": 32, "next_event": {"title",
"start": "16:30", "in_min": 48} | null, "privacy": false, "screen_view": false,
"activity": "<latest humanized event line>" | null}`
`next_event` comes from the cached calendar only (no new Google call more than once per 10 min).

### `deck_screen` `{"max_width": 960}` -> `{"type": "deck_screen", "jpeg_b64": str, "w": int, "h": int}`
A downscaled JPEG (quality ~55, max_width clamped 320..1280) of the primary monitor.
**Off unless the user turned it on**: at the laptop with `amrit deck screen on|off` (config
`[deck] screen_view = false` by default), or from the phone for 30 minutes (`deck_screen_set`).
When off: `{"type": "error", "message": "screen view is
off: run amrit deck screen on"}`. Never in local-only mode (whole link is off then anyway).
Max 2 frames / second per device: a faster request waits for its slot, and returns an error
only when several are already queued. Never written to disk or logs. Other errors (locked screen,
for one) also come as `{"type": "error", "message": ...}`.
`deck_state` and `deck_screen` are logged at most once a minute per device.

### `deck_screen_set` `{"on": true|false}` -> `{"type": "deck_screen_set", "on": bool, "laptop_setting": bool, "until": epoch_seconds | null}` or `{"type":"error","message":str}`
In REMOTE_ALLOWED. `on: true` turns screen view on for 30 minutes (`until`); it is refused in
local-only mode. `on: false` ends it at once and also clears the laptop's own
`[deck] screen_view` setting. In the reply, `on` is the effective state. `until` is `null` when
it is off, or on only because of the laptop setting. `deck_state` carries the same as
`screen_view` (effective) and `screen_until` (epoch or `null`). Both changes are logged.

**The app must check the owner before `on: true`** (fingerprint / face, or the phone's PIN /
pattern / password, with `BiometricPrompt`). `AmritBridge` enforces it natively: it sends the
call only within 60 s of a successful check, one call per check, otherwise it ends the call with
`auth_required`. A phone with no screen lock cannot turn screen view on. Turning off needs no
check. Android 11+ asks for a strong (class 3) biometric or the screen lock; Android 10 and
older also accept a weak (class 2) biometric. The laptop cannot verify the check: it trusts the
paired token.

Bridge: `AmritNative.authenticate(callId, reason)` -> `window.amrit.onAuth(callId, ok, error)`,
`error` = `null`, `no_lock`, `cancelled`, `locked_out`, `busy` or `unavailable`.

### App
- New **Deck** tab (bottom nav): grid of big buttons for the actions above (sleep asks "hold to
  confirm" 1 s), a **Slides** mode (two huge Prev / Next halves, volume keys on the phone also
  flip slides while the mode is open if feasible), haptic tap on each press (`AmritNative.vibrate(ms)`).
- **Side display** mode (from Deck): full-screen, landscape-friendly, keeps the phone awake
  (`AmritNative.keepAwake(true|false)`): big clock + date, focus timer ring, cards waiting, next
  event countdown, CPU / RAM / battery bars, the latest activity line; refreshes `deck_state`
  every 3 s while visible, stops when hidden.
- **Screen** mode: shows `deck_screen` frames (~1 fps while visible, pinch-zoom). When screen
  view is off it shows a "Turn on screen view" button and asks for no frames; while on, a
  "Live · N min left" pill and "Turn off". The `amrit deck screen on` command is only a fallback
  hint under the laptop's error message. The Deck screen has the same control as a toggle row
  (app 1.4.0, versionCode 5). Disabled while offline.
- App version 1.1.0, versionCode 2 (same signing key, installs over 1.0).

## v1.3: side display = today's events + Claude Code panel

`deck_state` gains two fields (others unchanged; `timer` stays in the payload but the side
display no longer shows it):

```
"today": [ {"title": str, "start": "16:30" | "all day", "end": "17:30" | null,
            "in_min": 48 | null,      // minutes until start, null when started/past/all-day
            "now": bool, "past": bool} ],   // today's events in order, max 8, cached calendar
"claude": {
  "hooks": bool,                       // any Claude Code hook seen in the last 7 days
  "sessions": [ {"project": str,       // folder name only
                 "state": "working" | "needs_you" | "finished" | "idle",
                 "since_min": int,     // minutes in this state
                 "message": str | null // Notification text, e.g. "Claude needs your permission to use Bash"
               } ],                    // sessions active in the last 12 h, needs_you first, max 6
  "today": {"turns": int, "work_min": int}   // finished turns today; minutes Claude spent working
}
```

Session states come from Claude Code hooks sent through `amrit hook`: `SessionStart` -> idle,
`UserPromptSubmit` -> working (the prompt text is never stored or sent), `Notification` ->
needs_you, `Stop` -> finished (adds a turn and its working minutes), `SessionEnd` -> removed.
A session with no hook for 12 h is dropped. `amrit hook setup` prints the snippet for all five
events; `amrit hook install` makes an Approvals card that, after Yes, merges the hooks into
`~/.claude/settings.json` (backup kept, existing hooks preserved).

Laptop details (no field or name changes to the above):
- `today`: all-day events come first, with `now` and `past` both `false`. A timed event with no end
  has `end: null` and is `past` once it has started. With more than 8, finished ones are dropped
  first. `[]` when Google is not connected or in local-only mode.
- `since_min` counts from the last state change. After a `Notification` the session stays
  `needs_you` until `Stop` or the next prompt: none of the five hooks says "permission given".
- The "Claude is waiting for your input" Notification that follows a finished turn leaves the
  session `finished` (or `idle`), so it does not turn red.
- `SessionStart` caused by compacting is ignored, and one for a `working` session keeps it working.
- `work_min` is wall time from the prompt to `Stop` (permission waits included), since local
  midnight.

### Side display layout (v1.3)
Left: big clock + date, then the **next event** card (title, start, "in 48 min" countdown, or
"Now: <title>" if one is running). Middle: **Today** list (time + title, past ones dimmed, the
current one highlighted). Right: **Claude Code** panel: each session as a row (project, state
chip: Working spinner / Needs your OK in red with a pulse + one phone vibration when it first
appears / Finished x min ago), and a footer "Today: N turns · M min of Claude work". If
`hooks` is false: "Claude Code isn't connected yet — on the laptop run: amrit hook install".
Bottom strip: cards waiting, CPU / RAM / battery small bars, local-only badge. No timer ring.
