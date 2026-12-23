# Amrit roadmap (replanned 2026-12-23)

Goal: a light, free personal assistant for students that lives on the laptop, reacts on screen,
and reaches the phone when you are away. Ideas borrowed (designs only, no code copied) from
OpenClaw / NanoClaw (assistant in your phone chats, small and readable), Hermes Agent (learns
reusable skills, own scheduler), agent-notify (coding-agent hooks to phone), and the student
GitHub Actions + ntfy watchers (24/7 alerts with the laptop off).

## Done
- M0-M2: Tauri app, tray, single instance, `amrit start|stop`.
- M3: native Rust robot (6 MB, 4% CPU; Qt was 63 MB).

## Now
- **M4 web shot**: when a task finishes the robot shoots a web line across the screen
  (click-through layer sized to the shot only).
- **Coding-agent bridge**: Claude Code hooks (`amrit hook`) reach Amrit. The robot shoots a web
  when Claude Code finishes and raises its shield when it needs your OK; your phone gets an ntfy
  ping only when you are away from the PC. `amrit hook setup` prints the settings snippet.

## Next (in order)
1. **Done: Phone chat (Telegram bot)**: talk to Amrit from your phone, get Yes/No approval buttons there.
   Free Bot API, token in the keyring, off in local-only mode, only your chat id is answered.
2. **Done: Skills that learn (Hermes-style)**: after a multi-step job Amrit offers to save it as a named
   recipe ("weekly LeetCode report"), runnable again from the CLI or the phone
   chat (ring menu and schedule: later). Saving a recipe is an Approvals card.
3. **Done: Recurring jobs**: "every weekday 8am do X" on the existing daemon scheduler, listed and
   pausable in the window.
4. **Cloud watchers on free GitHub Actions**: internships (software / ML / hardware from your
   profile stack) and hackathons, pushed by ntfy even with the laptop off. Extends `watcher/`.
5. **Model switcher + optional Claude**: pick the model per task in the window. Optional
   bring-your-own Claude key (paid API, off by default): Haiku 5.5 for quick triage, summaries and
   the Morning Drop; Sonnet 5.6 for chat and coding help; Opus 5.6 only for hard planning. Prompt
   caching on, a monthly spend cap, blocked in local-only mode. Groq / Gemini / Ollama stay the
   free default.
6. **M5 native dialogs / Models panel**, **M6 voice** (push-to-talk in the Rust app), **M7
   installer + updater**, remove PySide6.

## Later
- Phone web UI over Tailscale (window in the phone browser, no port open to the internet).
- Sandboxed tools (NanoClaw idea): run shell-type tools in a restricted job object.
