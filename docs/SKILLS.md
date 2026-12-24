# Skills: learning tracker (v1)

One list of things you want to learn, shared by the laptop window and the phone app. Data
lives on the laptop in `~/.amrit/skills.json` (atomic write, owner-only, redacted, max 60
skills, log kept 400 days). The phone edits it over the phone link; the window over the local
bridge. Dates are local `YYYY-MM-DD`.

## Stored shape
```
{"skills": [{"id": "s3", "name": "Rust", "why": "systems + CLI tools",
             "status": "planned" | "learning" | "paused" | "done",
             "planned_start": "2026-12-20", "target": "2027-02-01" | null,
             "started": "2026-12-22" | null, "finished": null,
             "paused_on": null,
             "milestones": [{"id": "m1", "title": "Ownership & borrowing", "done": false,
                             "done_at": null}],
             "resources": [{"title": "The Rust Book", "url": "https://doc.rust-lang.org/book/"}],
             "created": "2026-12-24"}],
 "log": [{"skill": "s3", "date": "2026-12-24", "minutes": 30, "note": "chapter 4"}],
 "nudged": {"date": "2026-12-24", "ids": ["s3"]},
 "next": 4}                      // next skill number: an id is never used twice
```
Status changes: `learning` sets `started` (first time) ; `done` sets `finished`; logging time on
a `planned` skill moves it to `learning` (`started` = the logged date; an earlier backdated log
moves `started` back). `paused` sets `paused_on` (the day count freezes there); `planned` clears
`started`. Names are unique (ignoring case). `target` may not be before `planned_start`.

Errors come back as `{"type":"error","message":...}` (over the phone link, bad types or lengths
are HTTP 400). `skill_update` with `target: null` or `""` clears the target; dates sent as `""`
elsewhere mean "not given".

## Methods (local protocol; all also in REMOTE_ALLOWED with remote_params, and in the window's ALLOWED)
- `skill_list` {} -> `{"type": "skills", "skills": [skill + computed], "stats": stats}`
- `skill_add` {name, why?, planned_start? (default today), target?} -> `{"type":"skill","skill":...}`
- `skill_update` {id, name?, why?, status?, planned_start?, target?} -> skill
- `skill_delete` {id} -> `{"type":"ok"}` (also removes its log rows)
- `skill_log` {id, minutes 1..600, date? (today or up to 7 days back), note? <=120 chars} -> skill
- `skill_unlog` {id, date} -> skill (removes that day's entries for the skill: fix a mistake)
- `skill_plan` {id} -> skill with 5-8 milestones written by the quick model (local model in
  local-only mode); only when it has no milestones, or with `replace: true`. Fewer than 5 usable
  titles is an error (`message`), nothing is changed
- `skill_milestone` {id, milestone_id, done: bool} -> skill
- `skill_resource` {id, title, url (http/https only)} / `{id, remove_url}` -> skill

### Computed per skill (in skill_list / returned skill)
```
"days": {"since_planned": 12 | null,   // planned, start date passed, not started
         "until_start": 3 | null,      // planned, start in the future
         "learning_day": 9 | null,     // learning/paused: days since started, day 1 = start day
         "to_target": 21 | null,       // target set, not done (negative = overdue)
         "took": 34 | null},           // done: started -> finished
"label": "Planned 12 days ago, not started" | "Starts in 3 days" | "Day 9 of learning · 21 days to target"
         | "Overdue by 2 days" | "Learned in 34 days" | "Paused on day 9",
"minutes": {"total": 410, "week": 95, "today": 30},
"streak": 4,                  // consecutive days (ending today or yesterday) with time on this skill
"progress": 37,               // % milestones done (0 when none)
"next_milestone": "Traits" | null
```
Other labels: "Starts today", "Day 9 of learning · target is today", "Day 9 of learning" (no
target), "Paused" (never started), "Done" (marked done without ever starting). `took` and
`learning_day` count the start day as day 1. A planned skill with `planned_start` today has
`until_start: 0`. `week` is the last 7 days and `month` the last 30, both ending today (not
calendar weeks). `progress` is rounded down.

### stats (for the streak section)
```
"stats": {"streak": {"current": 6, "best": 14, "today_done": true},
          "today": 45, "week": 210, "month": 820, "total": 3120,      // minutes
          "heatmap": [{"date": "2026-06-28", "minutes": 0}, ...],     // last 182 days, oldest first
          "last14": [{"date": "2026-12-11", "minutes": 20}, ...],     // for the bar chart
          "by_skill_week": [{"id": "s3", "name": "Rust", "minutes": 95}],
          "counts": {"planned": 3, "learning": 2, "paused": 0, "done": 1},
          "stale": [{"id": "s5", "name": "Docker", "since_planned": 12}]}   // planned & overdue to start
```
Streak = consecutive days with any logged minutes, ending today (or yesterday if nothing yet
today; `today_done` says which).

## Nudges (one a day at most)
- Morning Drop gets one line when something is stale: "You planned to start Docker 12 days ago.
  20 minutes today?" (or "Rust: no time logged for 3 days").
- At `[skills] nudge_hour` (default 19): if a streak >= 2 is alive and nothing is logged today,
  push "🔥 Your 6-day learning streak ends at midnight. 15 min of Rust?" to Telegram (if paired)
  else ntfy. Not in local-only or focus mode. Config `[skills] nudges = true, nudge_hour = 19`.

## Chat (chat_actions)
"add skill Docker, start next monday, target march 1", "log 30 min rust", "I finished rust",
"pause docker", "how's my learning / what's my streak" (answered from stats, no guessing).

## UI (window tab "Skills" and phone tab "Skills")
Comic web-slinger theme (phone) / the window's own theme (laptop). Hand-drawn SVG charts, no
chart libraries, no network:
- **Streak hero**: big flame + current streak days, best streak, "today ✓ / not yet".
- **Heatmap**: GitHub-style grid of the last 26 weeks (5 intensity levels by minutes), month
  labels, tap/hover a cell for the day's minutes.
- **Last 14 days** bar chart (minutes/day), today highlighted; week / month / total numbers.
- **This week by skill**: donut (or stacked bar) of minutes per skill.
- **Skill cards**: name, status chip, the `label` line (red when stale/overdue), progress ring
  (% milestones), minutes total/week, per-skill streak, next milestone; buttons: +15 min,
  +30 min, custom minutes; tap to open details: milestones checklist (tick), "Make a plan"
  (skill_plan), resources (links open in the browser), edit, status, delete (confirm).
- "Add skill" form: name, why, planned start (date picker, default today), target (optional).
- Empty state invites adding the first skill.
- All text from the laptop goes in via textContent / the escaping renderer.
