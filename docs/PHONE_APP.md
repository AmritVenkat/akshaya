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
