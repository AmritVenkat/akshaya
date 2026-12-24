// Control deck: action buttons plus the Slides, Side display and Screen modes.
// Laptop text goes in with textContent only.
"use strict";
window.AmritDeck = ({ N, $, el, button, ask, has, explain, load, save, gate, SPIN, up, since, asleep }) => {
const ICONS = {   // static markup, never laptop data
  play_pause: '<path d="M4 5l9 7-9 7zM17 5v14M21 5v14"/>',
  prev_track: '<path d="M19 5l-10 7 10 7zM5 5v14"/>',
  next_track: '<path d="M5 5l10 7-10 7zM19 5v14"/>',
  vol_down: '<path d="M4 9h4l5-4v14l-5-4H4zM17 12h5"/>',
  vol_up: '<path d="M4 9h4l5-4v14l-5-4H4zM17 12h5M19.5 9.5v5"/>',
  mute: '<path d="M4 9h4l5-4v14l-5-4H4zM17 9l5 6M22 9l-5 6"/>',
  lock: '<path d="M6 11h12v9H6zM8 11V8a4 4 0 018 0v3"/>',
  screen_off: '<path d="M3 5h18v11H3zM9 20h6M4 3l16 16"/>',
  focus_25: '<path d="M12 3a9 9 0 100 18 9 9 0 000-18zM12 8a4 4 0 100 8 4 4 0 000-8z"/>',
  open_window: '<path d="M3 5h18v14H3zM3 9h18"/>',
  sleep: '<path d="M20 14A8 8 0 1110 4a7 7 0 0010 10z"/>',
  slides: '<path d="M3 4h18v12H3zM12 16v4M8 20h8M10 7l5 3-5 3z"/>',
  side: '<path d="M2 6h20v12H2zM6 10h6M6 14h3M16 10v4"/>',
  screen: '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12zM12 9a3 3 0 100 6 3 3 0 000-6z"/>',
};
const icon = (name) => `<svg viewBox="0 0 24 24" aria-hidden="true">${ICONS[name]}</svg>`;
const ACTIONS = [
  ["play_pause", "Play / Pause"], ["prev_track", "Prev"], ["next_track", "Next"],
  ["vol_down", "Vol −"], ["vol_up", "Vol +"], ["mute", "Mute"],
  ["lock", "Lock"], ["screen_off", "Screen off"], ["focus_25", "Focus 25"],
  ["open_window", "Open window"],
];
const MIN_GAP_MS = 150, HOLD_MS = 1000, STATE_MS = 3000, FRAME_MS = 1000, RETRY_MS = 5000, SYNC_MS = 15000;

// ---- actions ---------------------------------------------------------------------------

let toastTimer = 0;
function toast(text, bad) {
  const t = $("toast");
  t.textContent = text;
  t.className = bad ? "bad" : "";
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, bad ? 4000 : 900);
}

const lastPress = {};
async function act(action, params = {}) {
  if (!up()) { toast("Needs the laptop — reconnecting…", true); return; }
  const now = performance.now();
  if (now - (lastPress[action] || -1e9) < MIN_GAP_MS) return;
  lastPress[action] = now;
  N.vibrate(15);
  try {
    await ask("deck", { action, ...params }, 10000);
    toast(action === "sleep" ? "Laptop is asleep" : "Done");
    if (action === "sleep") asleep();
  } catch (e) {
    toast(e.message, true);
  }
}

function key(name, label, onClick) {
  const b = button("", "key", onClick);
  b.innerHTML = icon(name);
  b.append(el("span", "", label));
  return b;
}

// Sleep: only a 1 s hold sends it, with a ring filling meanwhile.
let holdTimer = 0, held = null;
function release() {
  clearTimeout(holdTimer);
  if (held) held.classList.remove("holding");
  held = null;
}
function holdKey() {
  const b = key("sleep", "Hold to sleep", null);
  b.classList.add("hold", "needs");
  b.insertAdjacentHTML("beforeend", '<svg class="fill" viewBox="0 0 36 36" aria-hidden="true"><circle cx="18" cy="18" r="16" pathLength="100"/></svg>');
  const press = () => {
    if (held) return;
    held = b;
    N.vibrate(15);
    b.classList.add("holding");
    holdTimer = setTimeout(() => { release(); act("sleep", { confirm: true }); }, HOLD_MS);
  };
  b.addEventListener("pointerdown", (e) => { if (e.button === 0) press(); });
  for (const type of ["pointerup", "pointercancel", "pointerleave", "blur", "keyup"]) b.addEventListener(type, release);
  b.addEventListener("keydown", (e) => {
    if ((e.key === "Enter" || e.key === " ") && !e.repeat) { e.preventDefault(); press(); }
  });
  b.addEventListener("contextmenu", (e) => e.preventDefault());
  return b;
}

function show() {
  const ok = has("deck");
  $("deckoff").hidden = ok;
  $("modes").hidden = $("deckgrid").hidden = !ok;
  paintScreen();
}

// ---- modes -----------------------------------------------------------------------------

let mode = null, run = 0, timer = 0, ticker = 0, toolsTimer = 0, landscape = false;

function enterMode(name) {
  exitMode();
  mode = name;
  N.vibrate(15);
  $(name).hidden = false;
  N.keepAwake(true);
  N.immersive(true);
  if (name === "slides") N.captureVolumeKeys(true);
  if (name === "side") showTools();
  if (name === "screenview") { screenNote(""); resetScreen(); }
  resume();
}

/** true if there was a mode to leave. */
function exitMode() {
  release();
  if (!mode) return false;
  pause();
  $(mode).hidden = true;
  mode = null;
  N.keepAwake(false);
  N.immersive(false);
  N.captureVolumeKeys(false);
  setLandscape(false);
  return true;
}

function pause() {
  release();
  run++;   // answers still in flight are dropped
  clearTimeout(timer);
  clearInterval(ticker);
}

function resume() {
  pause();
  if (mode === "side") {
    tick();
    ticker = setInterval(tick, 500);
    showSaved();
    pollState(run);
  } else if (mode === "screenview") {
    ticker = setInterval(tickScreen, 1000);
    view.on = null;   // ask the laptop again
    pollFrame(run);
  }
}

function onKey(k) {
  if (mode !== "slides") return;
  act(k === "vol_up" ? "slide_next" : "slide_prev");
}

// ---- side display ----------------------------------------------------------------------

let state = null, stateAt = 0, clockOffset = 0;
let needing = new Map();   // project -> sessions waiting for an OK when last seen
let drawn = {};            // what each list shows, so animations are not restarted needlessly

function showTools() {
  $("sidetools").hidden = false;
  clearTimeout(toolsTimer);
  toolsTimer = setTimeout(() => { $("sidetools").hidden = true; }, 4000);
}

function setLandscape(on) {
  landscape = on;
  N.setLandscape(on);
  $("rotate").setAttribute("aria-pressed", String(on));
  $("rotate").textContent = on ? "Unlock rotation" : "Lock landscape";
}

const minutesNow = () => { const d = new Date(); return d.getHours() * 60 + d.getMinutes(); };
const two = (n) => String(n).padStart(2, "0");
const span = (min) => (min < 60 ? `${min} min` : `${Math.floor(min / 60)} h ${min % 60} min`);
const list = (v) => (Array.isArray(v) ? v.filter((x) => x && typeof x === "object") : []);
// A saved day is not today: its events must not be shown as today's.
const sameDay = () => new Date(stateAt).toDateString() === new Date().toDateString();

// Clock and countdowns run on the phone between refreshes, anchored to the laptop's values.
function tick() {
  const m = ((minutesNow() + clockOffset) % 1440 + 1440) % 1440;
  $("clock").textContent = `${two(Math.floor(m / 60))}:${two(m % 60)}`;
  if (state) paintNext();
}

function paintNext() {
  const passed = Math.floor((Date.now() - stateAt) / 60000);
  const today = sameDay() ? list(state.today) : [];
  const now = today.find((e) => e.now);
  const ev = sameDay() ? state.next_event : null;
  const inMin = ev ? Math.max(0, Number(ev.in_min) - passed) || 0 : 0;
  const soon = ev ? (inMin ? `in ${span(inMin)}` : "starting now") : "";
  $("nextcard").classList.toggle("running", !!now);
  $("eventkind").textContent = now ? "Happening now" : "Next up";
  $("eventtitle").textContent = now ? `Now: ${now.title}` : ev ? ev.title : "Nothing coming up";
  $("eventwhen").textContent = now ? (now.end ? `${now.start} – ${now.end}` : now.start)
    : ev ? `${ev.start} · ${soon}` : "";
  $("eventthen").textContent = now && ev ? `Then ${ev.title} · ${soon}` : "";
}

/** Rebuilds a list only when what it shows has changed. */
function redraw(id, data, build) {
  const sig = JSON.stringify(data);
  if (drawn[id] === sig) return;
  drawn[id] = sig;
  $(id).replaceChildren(...build());
}

function paintToday() {
  const has_ = Array.isArray(state.today) && sameDay();
  $("todaycard").hidden = !has_;
  if (!has_) return;
  const items = list(state.today);
  redraw("todaylist", items.map((e) => [e.title, e.start, e.now, e.past]), () => {
    if (!items.length) return [el("li", "muted", "No events today.")];
    return items.map((e) => {
      const li = el("li", e.now ? "now" : e.past ? "past" : "");
      li.append(el("b", "", e.start), el("span", "", e.title));
      return li;
    });
  });
  const cur = $("todaylist").querySelector(".now") || $("todaylist").querySelector("li:not(.past)");
  if (cur) $("todaylist").scrollTop = Math.max(0, cur.offsetTop - $("todaylist").offsetTop - cur.offsetHeight);
}

const STATES = { working: "Working", needs_you: "Needs your OK", finished: "Finished", idle: "Idle" };

function sessionRow(s) {
  const kind = STATES[s.state] ? s.state : "idle";
  const row = el("div", "session " + kind);
  const head = el("div", "row");
  const chip = el("span", "chip " + kind);
  if (kind === "working") chip.innerHTML = SPIN;
  const age = s.since > 0 ? `${span(s.since)} ago` : "just now";
  chip.append(kind === "finished" ? `Finished ${age}` : STATES[kind]);
  head.append(el("strong", "", s.project || "session"), chip);
  row.append(head);
  if (kind === "needs_you" && s.message) row.append(el("p", "msgline", s.message));
  return row;
}

const sessions = () => {
  const passed = Math.floor((Date.now() - stateAt) / 60000);
  return list(state.claude && state.claude.sessions).map((s) =>
    ({ project: String(s.project || ""), state: s.state, message: s.message || "", since: (Number(s.since_min) || 0) + passed }));
};

function footText(c) {
  if (!c.hooks) return "";
  const t = c.today || {};
  return `Today: ${Number(t.turns) || 0} turn${t.turns === 1 ? "" : "s"} · ${Number(t.work_min) || 0} min of Claude work`;
}

function claudeRows(c, rows) {
  if (!c.hooks) {
    const p = el("p", "muted", "Claude Code isn't connected yet — on the laptop run: ");
    p.append(el("code", "", "amrit hook install"));
    return [p];
  }
  return rows.length ? rows.map(sessionRow) : [el("p", "muted", "No sessions in the last 12 hours.")];
}

function paintClaude() {
  const c = state.claude && typeof state.claude === "object" ? state.claude : null;
  $("claudecard").hidden = $("claudehome").hidden = !c;
  if (!c) return;
  const all = sessions();
  redraw("clrows", [c.hooks, all], () => claudeRows(c, all));
  redraw("chrows", [c.hooks, all.slice(0, 2)], () => claudeRows(c, all.slice(0, 2)));
  $("clfoot").textContent = $("chfoot").textContent = footText(c);
  const waiting = all.some((s) => s.state === "needs_you");
  $("claudehome").classList.toggle("alert", waiting);
  $("claudecard").classList.toggle("alert", waiting);
}

// One buzz when a session starts waiting for an OK; none while it keeps waiting.
function buzz(c) {
  const seen = new Map();
  for (const s of list(c && c.sessions)) {
    if (s.state === "needs_you") seen.set(s.project, (seen.get(s.project) || 0) + 1);
  }
  if ([...seen].some(([project, n]) => n > (needing.get(project) || 0))) N.vibrate(60);
  needing = seen;
}

function meter(label, pct, text) {
  const row = el("div", "meter");
  const bar = el("div", "bar"), fill = el("i");
  bar.append(fill);
  row.append(el("span", "muted", label), bar, el("span", "", text));
  setMeter(row, label, pct, text);
  return row;
}
function setMeter(row, label, pct, text) {
  const [name, bar, value] = row.children;
  name.textContent = label;
  bar.firstChild.style.width = Math.max(0, Math.min(100, Number(pct) || 0)) + "%";
  value.textContent = text;
}

let bars = null;
function paintMeters(s) {
  const b = s.battery, ram = s.ram || {};
  const rows = [
    ["CPU", s.cpu, s.cpu == null ? "–" : `${s.cpu}%`],
    ["RAM", ram.pct, ram.pct == null ? "–" : `${ram.pct}%`],
    [b && b.charging ? "CHG" : "BAT", b ? b.pct : 0, b ? `${b.pct}%` : "none"],
  ];
  if (!bars) {
    bars = rows.map((r) => meter(...r));
    $("meters").replaceChildren(...bars);
  } else rows.forEach((r, i) => setMeter(bars[i], ...r));   // in place, so the bars animate
}

// live: fresh from the laptop. A saved one is older: it must not move the phone's clock.
function paintState(s, at = Date.now(), live = true) {
  state = s;
  stateAt = at;
  const [h, m] = String(s.time).split(":").map(Number);
  if (live && Number.isFinite(h) && Number.isFinite(m)) clockOffset = h * 60 + m - minutesNow();
  $("date").textContent = live || sameDay() ? s.date || "" : "";
  $("waiting").textContent = `${s.pending || 0} card${s.pending === 1 ? "" : "s"} waiting`;
  $("waiting").className = s.pending ? "some" : "";
  $("sideprivacy").hidden = !s.privacy;
  if (live) buzz(s.claude);
  if (live) applyView(s);   // a saved answer says nothing about now
  paintMeters(s);
  paintToday();
  paintClaude();
  tick();
}

function showSaved() {
  const c = state ? null : load("deck");
  if (!c) return;
  try { paintState(c.data, c.at, false); } catch { state = null; }
}

async function getState() {
  const at = since(), seq = viewSeq;
  const s = await ask("deck_state", {}, 10000);
  if (seq !== viewSeq) { delete s.screen_view; delete s.screen_until; }   // older than the last change
  if (at === since()) save("deck", s, at);
  return s;
}

// For Home's Claude Code card, and so the side display has a copy when the laptop is away.
async function refresh() {
  if (!up() || !has("deck_state") || mode === "side") return;
  const at = since();
  try {
    const s = await getState();
    if (at === since() && mode !== "side") paintState(s);
  } catch { /* the banner says why */ }
}

function reset() {
  state = bars = null;
  view = { on: null, until: null };
  viewSeq++;
  needing = new Map();
  drawn = {};
  for (const id of ["meters", "todaylist", "clrows", "chrows"]) $(id).replaceChildren();
  for (const id of ["date", "waiting", "eventtitle", "eventwhen", "eventthen", "sidestate", "clfoot", "chfoot"]) $(id).textContent = "";
  for (const id of ["sideprivacy", "todaycard", "claudecard", "claudehome"]) $(id).hidden = true;
}

async function pollState(mine) {
  let wait = STATE_MS;
  try {
    const s = await getState();
    if (mine !== run) return;
    paintState(s);
    $("sidestate").textContent = "";
    $("side").classList.remove("stale");
  } catch (e) {
    if (mine !== run) return;
    $("sidestate").textContent = e.message;
    $("sideprivacy").hidden = e.code !== "local-only";
    $("side").classList.add("stale");
    if (e.code) wait = RETRY_MS;
  }
  timer = setTimeout(() => pollState(mine), wait);
}

// ---- screen view on / off --------------------------------------------------------------

const AUTH_ERRORS = {
  no_lock: "Set a screen lock on your phone first to use screen view",
  locked_out: "Too many tries. Unlock your phone, then try again.",
  unavailable: "Could not check that it is you. Try again.",
};
// on: null until the laptop has said. until: laptop epoch seconds, null when on at the laptop.
let view = { on: null, until: null }, viewSeq = 0, syncedAt = 0, switching = false;
const auths = new Map();
let authId = 0;

const authenticate = (reason) => new Promise((resolve) => {
  const id = String(++authId);
  auths.set(id, resolve);
  N.authenticate(id, reason);
});
function onAuth(id, ok, error) {
  const resolve = auths.get(id);
  auths.delete(id);
  if (resolve) resolve({ ok: ok === true, error });
}

function applyView(s) {
  if (typeof s.screen_view !== "boolean") return;
  view = { on: s.screen_view, until: s.screen_view ? Number(s.screen_until) || null : null };
  syncedAt = Date.now();
  paintScreen();
}

async function syncView() {
  try {
    const at = since();
    const s = await getState();
    if (at === since()) applyView(s);
  } catch { /* the frame request says why */ }
}

const expired = () => !!view.until && view.until * 1000 <= Date.now();
const minutesLeft = () => Math.max(1, Math.ceil((view.until * 1000 - Date.now()) / 60000));

function paintScreen() {
  const known = up() && view.on !== null && !expired();
  const live = known && view.on;
  const left = live && view.until ? `${minutesLeft()} min left` : "";
  $("screenrow").hidden = !has("deck_screen_set") || !has("deck");
  $("screenchip").textContent = live ? (left ? `Live · ${minutesLeft()} min` : "Live") : known ? "Off" : up() ? "…" : "Offline";
  $("screenchip").classList.toggle("live", live);
  $("screentoggle").textContent = live ? "Turn off" : "Turn on";
  $("screenpill").hidden = $("screenstop").hidden = !live;
  $("screenpill").textContent = left ? `Live · ${left}` : "Live";
  if (mode !== "screenview") return;
  if (view.on === false) {
    clearFrame();
    $("screenoff").hidden = false;
    $("screenstate").textContent = up() ? "" : "Needs the laptop — reconnecting…";
  } else if (view.on) $("screenoff").hidden = true;
}

function clearFrame() {
  $("frame").hidden = true;
  $("frame").removeAttribute("src");
}

// The line under the big button: a phone problem, or the laptop's own message.
function screenNote(text, fromLaptop) {
  $("screenoffmsg").textContent = text;
  $("screenoffmsg").hidden = !text;
  $("screenfallback").hidden = !fromLaptop;
}

async function setScreen(on) {
  if (switching) return;
  if (!up()) { toast("Needs the laptop — reconnecting…", true); return; }
  switching = true;
  const buttons = [$("screenon"), $("screenstop"), $("screentoggle")];
  for (const b of buttons) { b.dataset.busy = "1"; b.disabled = true; }
  N.vibrate(15);
  screenNote("");
  $("toast").hidden = true;
  try {
    if (on) {
      const a = await authenticate("Show your laptop screen on this phone");
      if (!a.ok) {
        if (a.error !== "cancelled" && a.error !== "busy") {
          const text = AUTH_ERRORS[a.error] || AUTH_ERRORS.unavailable;
          screenNote(text);
          if (mode !== "screenview") toast(text, true);   // screen mode shows it under the button
        }
        return;
      }
    }
    const at = since();
    const r = await ask("deck_screen_set", { on }, 10000);
    if (at !== since()) return;
    viewSeq++;
    applyView({ screen_view: !!r.on, screen_until: r.until });
    if (mode === "screenview") resume();   // drops frames in flight, starts over
  } catch (e) {
    screenNote(e.message, !e.code && on);
    if (mode !== "screenview" || !on) toast(e.message, true);
  } finally {
    switching = false;
    for (const b of buttons) delete b.dataset.busy;
    gate();
  }
}

// Counts the pill down; at the end the picture goes and the laptop is asked again.
function tickScreen() {
  if (view.on && expired()) {
    view = { on: null, until: null };
    clearFrame();
    resume();
    return;
  }
  paintScreen();
}

// ---- screen ----------------------------------------------------------------------------

let zoom = 1, panX = 0, panY = 0;
const pointers = new Map();

function applyZoom() {
  const stage = $("stage");
  const maxX = stage.clientWidth * (zoom - 1) / 2, maxY = stage.clientHeight * (zoom - 1) / 2;
  panX = Math.max(-maxX, Math.min(maxX, panX));
  panY = Math.max(-maxY, Math.min(maxY, panY));
  $("frame").style.transform = `translate(${panX}px, ${panY}px) scale(${zoom})`;
}

function resetScreen() {
  zoom = 1;
  panX = panY = 0;
  pointers.clear();
  applyZoom();
  clearFrame();
  $("screenoff").hidden = true;
  $("screenstate").innerHTML = SPIN + "Connecting…";
}

async function pollFrame(mine) {
  // Frames are only asked for while the laptop says (or may say) that screen view is on.
  if (view.on !== true || Date.now() - syncedAt > SYNC_MS) await syncView();
  if (mine !== run) return;
  if (view.on === false) {
    paintScreen();
    timer = setTimeout(() => pollFrame(mine), RETRY_MS);
    return;
  }
  const started = Date.now();
  let wait = 0;
  const width = Math.max(320, Math.min(1280, Math.round(window.innerWidth * (window.devicePixelRatio || 1))));
  try {
    const f = await ask("deck_screen", { max_width: width }, 10000);
    if (mine !== run) return;
    $("frame").src = "data:image/jpeg;base64," + f.jpeg_b64;
    $("frame").hidden = false;
    $("screenoff").hidden = true;
    $("screenstate").textContent = "Pinch to zoom";
    if (view.on !== true) { view.on = true; paintScreen(); }
    wait = Math.max(0, FRAME_MS - (Date.now() - started));
  } catch (e) {
    if (mine !== run) return;
    wait = RETRY_MS;
    if (/screen view is off/i.test(e.message) && !/local-only/i.test(e.message)) {
      view = { on: false, until: null };
      paintScreen();
    } else {
      $("screenstate").textContent = e.code ? explain(e.code) : e.message;
    }
  }
  timer = setTimeout(() => pollFrame(mine), wait);
}

// One finger pans, two pinch around their midpoint, double tap resets.
let lastTap = 0;
const stage = $("stage");
stage.addEventListener("pointerdown", (e) => {
  if (e.target.closest("#screenoff")) return;   // capturing would swallow the button's click
  stage.setPointerCapture(e.pointerId);
  pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
  if (pointers.size > 1) { lastTap = 0; return; }
  if (e.timeStamp - lastTap < 300) { zoom = zoom > 1 ? 1 : 2.5; panX = panY = 0; applyZoom(); lastTap = 0; }
  else lastTap = e.timeStamp;
});
const pinch = () => {
  const [a, b] = [...pointers.values()];
  return { d: Math.hypot(a.x - b.x, a.y - b.y), x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
};
stage.addEventListener("pointermove", (e) => {
  const p = pointers.get(e.pointerId);
  if (!p) return;
  if (pointers.size === 1) {
    const dx = e.clientX - p.x, dy = e.clientY - p.y;
    if (Math.hypot(dx, dy) > 8) lastTap = 0;
    panX += dx;
    panY += dy;
    p.x = e.clientX;
    p.y = e.clientY;
  } else {
    const before = pinch();
    p.x = e.clientX;
    p.y = e.clientY;
    const after = pinch();
    const next = Math.max(1, Math.min(6, zoom * (before.d ? after.d / before.d : 1)));
    const box = stage.getBoundingClientRect();
    const cx = before.x - box.left - box.width / 2, cy = before.y - box.top - box.height / 2;
    panX = cx - (cx - panX) * next / zoom + after.x - before.x;
    panY = cy - (cy - panY) * next / zoom + after.y - before.y;
    zoom = next;
  }
  applyZoom();
});
for (const type of ["pointerup", "pointercancel"]) stage.addEventListener(type, (e) => pointers.delete(e.pointerId));
window.addEventListener("resize", () => { if (mode === "screenview") applyZoom(); });

// ---- wiring ----------------------------------------------------------------------------

const needs = (b) => { b.classList.add("needs"); return b; };
$("modes").append(
  needs(key("slides", "Slides", () => enterMode("slides"))),
  key("side", "Side display", () => enterMode("side")),   // only shows things: works offline
  needs(key("screen", "Screen", () => enterMode("screenview"))),
);
$("deckgrid").append(...ACTIONS.map(([action, label]) => needs(key(action, label, () => act(action)))), holdKey());
for (const id of ["slideprev", "slidenext", "slidestart", "slideend"]) needs($(id));
gate();
$("slideprev").onclick = () => act("slide_prev");
$("slidenext").onclick = () => act("slide_next");
$("slidestart").onclick = () => act("slide_start");
$("slideend").onclick = () => act("slide_end");
$("screenon").onclick = () => setScreen(true);
$("screenstop").onclick = () => setScreen(false);
$("screentoggle").onclick = () => setScreen(!$("screenchip").classList.contains("live"));
setInterval(() => { if (!document.hidden && !mode) paintScreen(); }, 5000);   // keeps the Deck row current
$("rotate").onclick = () => { setLandscape(!landscape); showTools(); };
$("side").addEventListener("click", showTools);
for (const b of document.querySelectorAll("[data-exit]")) b.addEventListener("click", (e) => { e.stopPropagation(); exitMode(); });

return { show, exitMode, pause, resume, onKey, onAuth, paintScreen, refresh, restore: showSaved, reset, toast };
};
