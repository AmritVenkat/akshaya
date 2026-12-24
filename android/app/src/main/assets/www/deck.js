// Control deck: action buttons plus the Slides, Side display and Screen modes.
// Laptop text goes in with textContent only.
"use strict";
window.AmritDeck = ({ N, $, el, button, ask, has, explain, load, save, gate, up, since, asleep }) => {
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
const MIN_GAP_MS = 150, HOLD_MS = 1000, STATE_MS = 3000, FRAME_MS = 1000, RETRY_MS = 5000;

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
  if (name === "screenview") resetScreen();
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
  } else if (mode === "screenview") pollFrame(run);
}

function onKey(k) {
  if (mode !== "slides") return;
  act(k === "vol_up" ? "slide_next" : "slide_prev");
}

// ---- side display ----------------------------------------------------------------------

let state = null, stateAt = 0, clockOffset = 0;
const totals = {};   // timer label -> longest remaining seen, for the ring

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

// Clock and countdowns run on the phone between refreshes, anchored to the laptop's values.
function tick() {
  const m = ((minutesNow() + clockOffset) % 1440 + 1440) % 1440;
  $("clock").textContent = `${two(Math.floor(m / 60))}:${two(m % 60)}`;
  if (!state) return;
  const passed = (Date.now() - stateAt) / 1000;
  const t = state.timer;
  const left = t ? Math.max(0, Math.round(t.remaining_s - passed)) : 0;
  let total = 0;
  if (t) total = totals[t.label] = Math.max(totals[t.label] || 0, t.remaining_s, t.focus ? 25 * 60 : 1);
  $("arc").style.strokeDashoffset = String(t ? 100 - 100 * left / total : 100);
  $("arc").style.opacity = left ? "1" : "0";
  $("timerleft").textContent = t ? `${Math.floor(left / 60)}:${two(left % 60)}` : "—";
  $("timerlabel").textContent = t ? t.label || (t.focus ? "Focus" : "Timer") : "No timer";
  const ev = state.next_event;
  $("eventtitle").textContent = ev ? ev.title : "Nothing coming up";
  const inMin = ev ? Math.ceil(ev.in_min - passed / 60) : 0;
  const soon = inMin <= 0 ? "now" : inMin < 60 ? `in ${inMin} min` : `in ${Math.floor(inMin / 60)} h ${inMin % 60} min`;
  $("eventwhen").textContent = ev ? `${ev.start} · ${soon}` : "";
}

function meter(label, pct, text) {
  const row = el("div", "meter");
  const bar = el("div", "bar"), fill = el("i");
  fill.style.width = Math.max(0, Math.min(100, Number(pct) || 0)) + "%";
  bar.append(fill);
  row.append(el("span", "muted", label), bar, el("span", "", text));
  return row;
}

let bars = null;
function paintMeters(s) {
  const b = s.battery, ram = s.ram || {};
  const rows = [
    ["CPU", s.cpu, `${s.cpu}%`],
    ["RAM", ram.pct, `${ram.used_gb} / ${ram.total_gb} GB`],
    [b && b.charging ? "Charging" : "Battery", b ? b.pct : 0, b ? `${b.pct}%` : "none"],
  ];
  if (!bars) {
    bars = rows.map((r) => meter(...r));
    $("meters").replaceChildren(...bars);
    return;
  }
  // Update in place so the bars can animate.
  rows.forEach(([label, pct, text], i) => {
    const [name, bar, value] = bars[i].children;
    name.textContent = label;
    bar.firstChild.style.width = Math.max(0, Math.min(100, Number(pct) || 0)) + "%";
    value.textContent = text;
  });
}

// live: fresh from the laptop. A saved one is older: it must not move the phone's clock.
function paintState(s, at = Date.now(), live = true) {
  state = s;
  stateAt = at;
  const [h, m] = String(s.time).split(":").map(Number);
  if (live && Number.isFinite(h) && Number.isFinite(m)) clockOffset = h * 60 + m - minutesNow();
  const sameDay = new Date(at).toDateString() === new Date().toDateString();
  $("date").textContent = live || sameDay ? s.date || "" : "";
  $("waiting").textContent = `${s.pending || 0} card${s.pending === 1 ? "" : "s"} waiting`;
  $("waiting").className = s.pending ? "some" : "";
  $("sideprivacy").hidden = !s.privacy;
  $("activity").textContent = s.activity || "";
  paintMeters(s);
  tick();
}

function showSaved() {
  const c = state ? null : load("deck");
  if (!c) return;
  try { paintState(c.data, c.at, false); } catch { state = null; }
}

async function getState() {
  const at = since();
  const s = await ask("deck_state", {}, 10000);
  if (at === since()) save("deck", s, at);
  return s;
}

// Keeps a copy for the side display, so it has something to show when the laptop is away.
async function refresh() {
  if (!has("deck_state") || mode === "side") return;
  try { await getState(); } catch { /* the banner says why */ }
}

function reset() {
  state = bars = null;
  $("meters").replaceChildren();
  for (const id of ["date", "waiting", "eventtitle", "eventwhen", "activity", "timerleft", "timerlabel", "sidestate"]) $(id).textContent = "";
  $("sideprivacy").hidden = true;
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
  $("frame").removeAttribute("src");
  $("frame").hidden = $("screenoff").hidden = true;
  $("screenstate").textContent = "Connecting…";
}

async function pollFrame(mine) {
  const started = Date.now();
  let wait = 0;
  const width = Math.max(320, Math.min(1280, Math.round(window.innerWidth * (window.devicePixelRatio || 1))));
  try {
    const f = await ask("deck_screen", { max_width: width }, 10000);
    if (mine !== run) return;
    $("frame").src = "data:image/jpeg;base64," + f.jpeg_b64;
    $("frame").hidden = false;
    $("screenoff").hidden = true;
    $("screenstate").textContent = "Live · pinch to zoom";
    wait = Math.max(0, FRAME_MS - (Date.now() - started));
  } catch (e) {
    if (mine !== run) return;
    wait = RETRY_MS;
    if (/screen view is off/i.test(e.message)) {
      $("frame").hidden = true;
      $("frame").removeAttribute("src");
      $("screenoff").hidden = false;
      $("screenoffmsg").textContent = e.message;
      $("screenstate").textContent = "";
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
$("rotate").onclick = () => { setLandscape(!landscape); showTools(); };
$("side").addEventListener("click", showTools);
for (const b of document.querySelectorAll("[data-exit]")) b.addEventListener("click", (e) => { e.stopPropagation(); exitMode(); });

return { show, exitMode, pause, resume, onKey, refresh, reset, toast };
};
