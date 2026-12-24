// The phone UI. It reaches the laptop only through the native `AmritNative` bridge.
// Untrusted text (chat, cards, brief) goes in with textContent or the escaping md().
"use strict";
(() => {
const N = window.AmritNative;
const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined && text !== null) e.textContent = String(text);
  return e;
};
const button = (label, cls, onClick) => {
  const b = el("button", cls, label);
  b.type = "button";
  b.addEventListener("click", onClick);
  return b;
};

const ERRORS = {
  unreachable: "Laptop not reachable — is it awake, with Tailscale on?",
  "local-only": "Local-only mode is on (turn it off on the laptop)",
  unpaired: "This phone is not paired any more.",
  banned: "Too many failed tries. The laptop blocks this phone for 10 minutes.",
  not_allowed: "The laptop does not allow that from a phone.",
  bad_host: "Refused: that address is not a Tailscale address.",
  bad_code_text: "That is not an Amrit pairing link.",
  pair_refused: "The code is wrong or has expired. Run “amrit phone app” again.",
  too_many_devices: "Too many phones are paired. On the laptop run “amrit phone revoke <id>”.",
  bad_reply: "The laptop sent an answer the app could not read.",
  scanner: "The scanner is not available. Paste the link instead.",
  timeout: "The laptop took too long to answer.",
  asleep: "Laptop is asleep. Wake it to reconnect.",
  auth_required: "Confirm it is you first.",
};
const explain = (code) => ERRORS[code] || `Something went wrong (${code}).`;

// A web being spun: the loading mark. Static markup, never laptop data.
const HEX = (r) => "M" + [0, 1, 2, 3, 4, 5].map((i) =>
  `${(20 + r * Math.cos(i * Math.PI / 3)).toFixed(1)} ${(20 + r * Math.sin(i * Math.PI / 3)).toFixed(1)}`).join("L") + "Z";
const SPIN = `<svg class="webspin" viewBox="0 0 40 40" role="img" aria-label="Loading"><path pathLength="100" d="M2 20H38M11 4.4L29 35.6M29 4.4L11 35.6${HEX(6)}${HEX(12)}${HEX(18)}"/></svg>`;

// ---- offline cache ---------------------------------------------------------------------
// The last successful answers, shown while the laptop is away. Storage may be missing or full:
// every access is guarded and the app works without it.

const CACHE = "amrit.cache.v1.";
const SCREENS = ["state", "brief", "inbox", "recipes", "jobs", "deck", "skills"];
const CHAT_KEEP = 40;
let epoch = 0;   // bumped on unpair, so late answers are never cached

function save(key, data, since = epoch) {
  if (since !== epoch) return;
  try { localStorage.setItem(CACHE + key, JSON.stringify({ at: Date.now(), data })); } catch { /* no storage */ }
}
function load(key) {
  try {
    const v = JSON.parse(localStorage.getItem(CACHE + key));
    return v && typeof v.at === "number" && v.data != null ? v : null;
  } catch { return null; }
}
function clearCache() {
  epoch++;
  for (const key of [...SCREENS, "chat"]) {
    try { localStorage.removeItem(CACHE + key); } catch { /* no storage */ }
  }
}

// ---- bridge ----------------------------------------------------------------------------

const calls = new Map();   // callId -> {onMsg, done}
let nextId = 1;

function open(start, onMsg, timeoutMs, probe) {
  const id = String(nextId++);
  let timer = 0;
  const promise = new Promise((resolve) => {
    calls.set(id, {
      onMsg,
      done: (error) => { clearTimeout(timer); resolve(error); },
    });
  });
  if (timeoutMs) {
    timer = setTimeout(() => {
      const c = calls.get(id);
      if (!c) return;
      calls.delete(id);
      N.cancel(id);
      c.done("timeout");
      if (!probe) connect();   // one slow call is not proof the laptop is gone: ask it
    }, timeoutMs);
  }
  start(id);
  return { id, promise, cancel: () => N.cancel(id) };
}

const stream = (method, params, onMsg) =>
  open((id) => N.call(id, method, JSON.stringify(params)), onMsg);

// One-shot request: resolves with the last message, or throws an Error with a code.
async function ask(method, params = {}, timeoutMs = 60000) {
  let last = null;
  const c = open((id) => N.call(id, method, JSON.stringify(params)), (m) => { if (m.type !== "event") last = m; }, timeoutMs);
  const error = await c.promise;
  if (error) throw Object.assign(new Error(explain(error)), { code: error });
  if (!last) throw new Error("The laptop sent no answer.");
  if (last.type === "error") throw new Error(last.message || "Amrit reported an error.");
  return last;
}

window.amrit = {
  onLine(id, line) {
    const c = calls.get(id);
    if (!c) return;
    let msg;
    try { msg = JSON.parse(line); } catch { return; }
    c.onMsg(msg);
  },
  onEnd(id, error) {
    const c = calls.get(id);
    if (!c) return;
    calls.delete(id);
    if (!error) goUp();
    else if (error === "unpaired" || DOWN.has(error)) goDown(error);
    c.done(error);
  },
  onPair(error) {
    $("scan").disabled = $("pairgo").disabled = false;
    if (error === "cancelled") { $("pairmsg").textContent = ""; return; }
    if (error) { $("pairmsg").textContent = explain(error); return; }
    $("pairtext").value = "";
    $("pairmsg").textContent = "";
    clearCache();   // nothing from an earlier laptop
    boot();
  },
  onKey(key) { deck.onKey(key); },
  onAuth(id, ok, error) { deck.onAuth(id, ok, error); },
  // MainActivity: the app is in front again, or Android has a network again.
  onResume() { if (!$("app").hidden) { if (up) connect(); else retryNow(); } },
  onNetwork() { if (!$("app").hidden && !up && !document.hidden) retryNow(); },
  back() {
    if (deck.exitMode() || skills.closeSheet()) return true;
    if ($("app").hidden || tab === "home") return false;
    show(SUB.has(tab) && cameFrom === "more" ? "more" : "home");
    return true;
  },
};

// ---- connection ------------------------------------------------------------------------

let tab = "home", privacy = false, pending = 0, night = false, worried = false;
let timerInfo = null, chatting = false, methods = null, robot = null, deck = null, skills = null;
const SUB = new Set(["deck", "saved", "settings"]);   // reached through More (or the Deck button)
let cameFrom = "home";

const DOWN = new Set(["unreachable", "local-only", "banned"]);
const DELAYS = [3000, 6000, 12000, 24000, 60000];
const HINT = "Needs the laptop — reconnecting…";
// up: the last word from the laptop was good. downCode: why not (null while first connecting).
let up = false, downCode = null, attempts = 0, retryTimer = 0, connecting = false, again = false;

const has = (m) => !methods || methods.includes(m);

function ago(ms) {
  const min = Math.floor(ms / 60000);
  if (min < 1) return "just now";
  if (min < 60) return `${min} min ago`;
  if (min < 60 * 48) return `${Math.floor(min / 60)} h ago`;
  return `${Math.floor(min / 1440)} days ago`;
}

function paintBanner() {
  $("banner").hidden = up;
  if (up) return;
  const at = Math.max(0, ...SCREENS.map((k) => load(k)?.at || 0));
  const head = downCode ? "Offline" : "Connecting…";
  $("bannerhead").textContent = at ? `${head} · showing data from ${ago(Date.now() - at)}` : head;
  $("bannertext").textContent = downCode ? explain(downCode) : "";
}

// Everything marked .needs works only with the laptop. Nothing is queued for later.
function gate() {
  document.body.classList.toggle("offline", !up);
  for (const b of document.querySelectorAll(".needs")) b.disabled = !up || !!b.dataset.busy;
  $("sendbtn").disabled = !up || chatting;
  for (const h of document.querySelectorAll(".offhint")) { h.textContent = HINT; h.hidden = up; }
  if (deck) deck.paintScreen();
}

function goUp() {
  if (up) return;
  const was = downCode;
  up = true;
  downCode = null;
  attempts = 0;
  clearTimeout(retryTimer);
  retryTimer = 0;
  paintBanner();
  gate();
  paintState();
  if (was) {
    deck.toast("Connected");
    if (!connecting) setTimeout(refreshAll);   // connect() does its own
  }
}

function goDown(code) {
  if (code === "unpaired") { forget(); return; }
  if (code === "unreachable" && downCode === "asleep") code = "asleep";
  if (code === "asleep" && !attempts) attempts = 1;   // give it time to fall asleep
  if (code === "local-only") privacy = true;
  up = false;
  downCode = code;
  stopWatch();
  fillEmpty();
  paintBanner();
  gate();
  paintState();
  if (!connecting && !retryTimer) schedule();
}

function schedule() {
  clearTimeout(retryTimer);
  retryTimer = 0;
  if (document.hidden || $("app").hidden) return;   // coming back retries at once
  const wait = DELAYS[Math.min(attempts++, DELAYS.length - 1)];
  retryTimer = setTimeout(() => { retryTimer = 0; connect(); }, wait);
}

// One attempt at a time: ask what the laptop offers, then reload every screen.
async function connect() {
  if (connecting) { again = true; return; }
  connecting = true;
  again = false;
  clearTimeout(retryTimer);
  retryTimer = 0;
  const since = epoch;
  const error = await loadMethods();
  connecting = false;
  if (since !== epoch) return;
  if (!error) { goUp(); refreshAll(); return; }
  goDown(error);
  if (again) connect();   // the network or the app came back while this one was waiting
}

function retryNow() {
  attempts = 0;
  connect();
}

function mood() {
  if (!up && downCode) return "asleep";
  if (chatting) return "thinking";
  if (pending > 0) return "needs_you";
  if (worried) return "worried";
  return night ? "asleep" : "idle";
}

let happyUntil = 0;
function paintState() {
  const pills = [el("span", "pill " + (up ? "on" : "off"), up ? "online" : downCode ? "offline" : "connecting…")];
  if (privacy) pills.push(el("span", "pill gold", "local-only"));
  pills.push(el("span", "pill" + (pending ? " gold" : ""), `${pending} card${pending === 1 ? "" : "s"} waiting`));
  if (timerInfo) pills.push(el("span", "pill on", `${timerInfo.label || "Timer"} ${Math.ceil((timerInfo.remaining_s || 0) / 60)} min`));
  $("pills").replaceChildren(...pills);
  $("badge").hidden = !pending;
  $("badge").textContent = pending > 99 ? "99" : String(pending);
  if (robot) robot.set(Date.now() < happyUntil ? "happy" : mood(), { offline: !up && !!downCode, privacy, badge: 0 });
}

function happy() {
  happyUntil = Date.now() + 2500;
  paintState();
  setTimeout(paintState, 2600);
}

// ---- home ------------------------------------------------------------------------------

function applyState(s, at) {
  pending = s.pending || 0;
  privacy = !!s.privacy;
  night = !!s.night;
  worried = !!s.worried;
  timerInfo = s.timer || null;
  if (timerInfo && at) {   // a saved timer has run on since
    const left = (timerInfo.remaining_s || 0) - (Date.now() - at) / 1000;
    timerInfo = left > 0 ? { ...timerInfo, remaining_s: left } : null;
  }
  paintState();
}

async function loadState() {
  if (!up) return;
  const since = epoch;
  try {
    const s = await ask("robot_state", {}, 20000);
    if (since !== epoch) return;
    save("state", s, since);
    applyState(s);
  } catch (e) { paintState(); /* the banner already says why */ }
}

function briefPart(title, part, lines) {
  const box = el("div");
  box.append(el("h3", "", title));
  if (!part) return null;
  if (!part.ok) { box.append(el("p", "muted", part.error)); return box; }
  const items = lines(part.data);
  if (!items.length) { box.append(el("p", "muted", "Nothing.")); return box; }
  const ul = el("ul");
  for (const t of items.slice(0, 6)) ul.append(el("li", "", t));
  box.append(ul);
  return box;
}

const when = (s) => (s && s.length > 10 ? s.slice(11, 16) : "all day");
let briefBusy = false;

function renderBrief(b) {
  const parts = [
    briefPart("Calendar", b.calendar, (d) => d.map((e) => `${when(e.start)}  ${e.summary}`)),
    briefPart("Tasks", b.tasks, (d) => d.map((t) => t.title + (t.due ? ` (due ${t.due.slice(0, 10)})` : ""))),
    briefPart("Important mail", b.mail, (d) => d.map((m) => `${m.from.split("<")[0].trim()}: ${m.subject}`)),
    briefPart("LeetCode", b.leetcode, (d) => [`Streak ${d.streak} days, ${d.submitted_today} submitted today`]),
  ].filter(Boolean);
  $("brief").className = "";
  $("brief").replaceChildren(...parts);
}

async function loadBrief(force) {
  if (!up || briefBusy || !has("brief")) return;
  briefBusy = true;
  const since = epoch;
  try {
    const b = (await ask("brief", force ? { force: true } : {}, 90000)).data || {};
    if (since === epoch) {
      save("brief", b, since);
      renderBrief(b);
    }
  } catch (e) {
    if (since === epoch && !load("brief")) note("brief", up ? e.message : NOTHING);
  }
  briefBusy = false;
}

// Live events: the robot reacts and the card count stays current.
let watching = null;
function startWatch() {
  if (!up || watching || !has("watch") || document.hidden) return;
  watching = stream("watch", { human: true, backlog: 0 }, (m) => {
    if (m.type !== "event") return;
    const ev = m.event || {};
    if (ev.type === "agent_hook" && ev.data) {
      if (ev.data.event === "Stop") robot.strike();
      if (ev.data.event === "Notification") robot.shield();
      deck.refresh();
    }
    if (ev.type === "approval_requested" || ev.type === "approval_answer") {
      loadState();
      loadInbox();
    }
  });
  const mine = watching;
  mine.promise.then(() => { if (watching === mine) watching = null; });
}
function stopWatch() {
  if (watching) watching.cancel();
  watching = null;
}

// ---- chat ------------------------------------------------------------------------------

let history = [], current = null;

function bubble(cls, text) {
  const b = el("div", "msg " + cls, text);
  $("log").append(b);
  $("log").scrollTop = $("log").scrollHeight;
  return b;
}

// The link accepts 64 KB per request: send the newest messages that fit.
function fitting(messages) {
  const size = (m) => new TextEncoder().encode(JSON.stringify(m)).length;
  let out = messages.slice(-12);
  while (out.length > 1 && (size(out) > 60000 || out[0].role !== "user")) out = out.slice(1);
  return out;
}

// Runs one streamed answer (chat, recipe or job) into a new bubble.
async function answer(method, params) {
  const box = bubble("bot");
  box.innerHTML = SPIN;
  let text = "", failed = "", painting = false, finished = false;
  const paint = () => {
    painting = false;
    const log = $("log"), atEnd = log.scrollHeight - log.scrollTop - log.clientHeight < 80;
    box.innerHTML = window.md(text);
    if (atEnd) log.scrollTop = log.scrollHeight;
  };
  setChatting(true);
  current = stream(method, params, (m) => {
    if (m.type === "chunk") text += m.text || "";
    else if (m.type === "done") { finished = true; text = m.text || text; }
    else if (m.type === "error") failed = m.message || "Amrit reported an error.";
    else return;
    if (!painting) { painting = true; requestAnimationFrame(paint); }
  });
  const mine = current;
  const error = await mine.promise;
  if (current !== mine) return null;   // "new chat" was pressed
  current = null;
  setChatting(false);
  if (text) paint();
  else box.remove();
  if (error) bubble("note", explain(error));
  else if (failed) bubble("note", failed);
  else if (!finished) bubble("note", "The answer was cut off.");
  if (finished) happy();
  return finished ? text : null;
}

function setChatting(on) {
  chatting = on;
  $("sendbtn").disabled = on || !up;
  paintState();
}

async function sendChat(text) {
  bubble("user", text);
  history.push({ role: "user", content: text });
  const reply = await answer("chat", { messages: fitting(history) });
  if (reply === null) {
    if (history.length && history[history.length - 1].role === "user") history.pop();
  } else {
    history.push({ role: "assistant", content: reply });
    saveChat();
  }
}

// Role and text only, the newest messages of this conversation.
function saveChat() {
  save("chat", history.slice(-CHAT_KEEP).map((m) => ({ role: m.role, text: m.content })));
}

function restoreChat() {
  const saved = load("chat")?.data;
  history = (Array.isArray(saved) ? saved : [])
    .filter((m) => m && (m.role === "user" || m.role === "assistant") && typeof m.text === "string")
    .map((m) => ({ role: m.role, content: m.text }));
  $("log").replaceChildren();
  for (const m of history) {
    const b = bubble(m.role === "user" ? "user" : "bot", m.role === "user" ? m.content : "");
    if (m.role !== "user") b.innerHTML = window.md(m.content);
  }
}

function newChat() {
  const old = history;
  history = [];
  if (current) { const c = current; current = null; c.cancel(); setChatting(false); }
  $("log").replaceChildren();
  save("chat", []);
  if (up && old.length > 1 && has("chat_end")) ask("chat_end", { messages: fitting(old) }, 120000).catch(() => {});
}

// ---- inbox -----------------------------------------------------------------------------

function cardView(card) {
  const p = card.payload || {};
  const box = el("article", "card");
  const head = el("div", "row");
  head.append(el("span", "kind", String(card.kind).replace(/_/g, " ")));
  if (p.deadline) head.append(el("span", "warn", "due " + p.deadline));
  box.append(head, el("h3", "", card.title));
  if (p.why) box.append(el("p", "muted", p.why));
  if (/^https?:\/\//i.test(p.url || "")) {
    const a = el("a", "", "Open link");
    a.href = p.url;
    box.append(a);
  }
  if (card.plan && card.plan.length) {
    box.append(el("p", "muted", "Yes will:"));
    const ul = el("ul", "muted");
    for (const step of card.plan) ul.append(el("li", "", step));
    box.append(ul);
  }
  const actions = el("div", "actions");
  const decide = async (yes) => {
    if (!up) return;
    for (const b of actions.children) { b.dataset.busy = "1"; b.disabled = true; }
    try {
      const r = await ask("decide", { id: card.id, yes }, 120000);
      $("decided").textContent = `${card.title}: ${r.status || (yes ? "done" : "rejected")}. ${r.result || ""}`;
      if (yes && r.status !== "failed") happy();
    } catch (e) {
      $("decided").textContent = e.message;
    }
    for (const b of actions.children) delete b.dataset.busy;
    gate();   // if the reload below cannot happen, the card stays, usable once reconnected
    await loadInbox();
    loadState();
  };
  actions.append(button("Yes", "primary needs", () => decide(true)), button("No", "needs", () => decide(false)));
  box.append(actions);
  return box;
}

function renderInbox(cards) {
  pending = cards.length;
  $("cards").replaceChildren(...(cards.length ? cards.map(cardView) : [el("p", "muted center-text", "No cards waiting. All clear.")]));
  gate();
  paintState();
}

async function loadInbox() {
  if (!up) return;
  const since = epoch;
  try {
    const cards = (await ask("inbox", {}, 30000)).cards || [];
    if (since !== epoch) return;
    save("inbox", cards, since);
    renderInbox(cards);
  } catch (e) {
    if (since === epoch && !load("inbox")) note("cards", up ? e.message : NOTHING);
  }
}

// ---- recipes and jobs ------------------------------------------------------------------

function runInChat(label, method, params) {
  if (!up) return;
  if (chatting) { $("savedmsg").textContent = "Wait for the current answer to finish."; return; }
  show("chat");
  bubble("user", label);
  answer(method, params);
}

function savedCard(title, lines, buttons) {
  const box = el("article", "card");
  box.append(el("h3", "", title));
  for (const t of lines) box.append(el("div", "muted", t));
  const row = el("div", "actions");
  row.append(...buttons);
  box.append(row);
  return box;
}

const LISTS = {
  recipes: {
    method: "recipe_list", field: "recipes", empty: "No saved recipes yet.",
    view: (r) => savedCard(r.title || r.name, [r.prompt || ""], [
      button("Run now", "primary needs", () => runInChat(`Run recipe “${r.title || r.name}”`, "recipe_run", { name: r.name })),
    ]),
  },
  jobs: {
    method: "job_list", field: "jobs", empty: "No recurring jobs.",
    view: (j) => {
      const next = j.paused ? "paused" : j.next_run ? "next " + new Date(j.next_run * 1000).toLocaleString() : "not scheduled";
      return savedCard(j.title, [j.describe || "", next], [
        button("Run now", "primary needs", () => runInChat(`Run job “${j.title}”`, "job_run", { id: j.id })),
        button(j.paused ? "Resume" : "Pause", "needs", async (e) => {
          const b = e.target;
          if (!up) return;
          b.dataset.busy = "1";
          b.disabled = true;
          try {
            await ask(j.paused ? "job_resume" : "job_pause", { id: j.id }, 30000);
            loadSaved();
          } catch (err) {
            $("savedmsg").textContent = err.message;
            delete b.dataset.busy;
            gate();
          }
        }),
      ]);
    },
  },
};

function renderList(target, items) {
  const { view, empty } = LISTS[target];
  $(target).replaceChildren(...(items.length ? items.map(view) : [el("p", "muted", empty)]));
  gate();
}

async function loadList(target) {
  const { method, field } = LISTS[target];
  if (!has(method)) { note(target, "Not available from the phone."); return; }
  if (!up) return;
  const since = epoch;
  try {
    const items = (await ask(method, {}, 30000))[field] || [];
    if (since !== epoch) return;
    save(target, items, since);
    renderList(target, items);
  } catch (e) {
    if (since === epoch && !load(target)) note(target, up ? e.message : NOTHING);
  }
}

function loadSaved() {
  $("savedmsg").textContent = "";
  loadList("recipes");
  loadList("jobs");
}

// ---- saved screens ---------------------------------------------------------------------

const NOTHING = "Nothing saved yet. It loads when the laptop is reachable.";
const note = (target, text) => {
  $(target).className = target === "brief" ? "muted" : "";
  const p = el("p", "muted", text);
  if (text === "Loading…") p.insertAdjacentHTML("afterbegin", SPIN);
  $(target).replaceChildren(p);
};

function renderCache() {
  const state = load("state"), brief = load("brief"), inbox = load("inbox");
  // A damaged entry must not stop the app from starting.
  const safely = (fn) => { try { fn(); } catch { /* skip it */ } };
  if (state) safely(() => applyState(state.data, state.at));
  if (brief) safely(() => renderBrief(brief.data));
  if (inbox) safely(() => renderInbox(inbox.data));
  for (const target of Object.keys(LISTS)) {
    const list = load(target);
    if (list) safely(() => renderList(target, list.data));
  }
  deck.restore();
  safely(() => skills.restore());
  restoreChat();
}

// Screens that have never had data say so instead of waiting forever.
function fillEmpty() {
  for (const [key, target] of [["brief", "brief"], ["inbox", "cards"], ["recipes", "recipes"], ["jobs", "jobs"], ["skills", "skillsbody"]]) {
    if (!load(key)) note(target, NOTHING);
  }
}

// ---- navigation and start --------------------------------------------------------------

function show(name) {
  cameFrom = tab;
  tab = name;
  skills.closeSheet();
  for (const s of document.querySelectorAll(".screen")) s.hidden = s.id !== name;
  for (const b of document.querySelectorAll("nav button")) {
    if (b.dataset.tab === (SUB.has(name) ? "more" : name)) b.setAttribute("aria-current", "page");
    else b.removeAttribute("aria-current");
  }
  if (name === "home") { robot.start(); loadState(); deck.refresh(); skills.refresh(); }
  else robot.stop();
  if (name === "inbox") loadInbox();
  if (name === "saved") loadSaved();
  if (name === "skills") { skills.render(); skills.refresh(); }   // render now that it has a size
  if (name === "deck") { deck.show(); deck.refresh(); }
}

async function loadMethods() {
  const c = open((id) => N.methods(id), (m) => { if (Array.isArray(m.methods)) methods = m.methods; }, 20000);
  return c.promise;
}

// Every screen, after connecting.
function refreshAll(force) {
  if (!up) return;
  startWatch();
  loadState();
  loadInbox();
  loadSaved();
  skills.refresh();
  deck.refresh();
  if (tab === "deck") deck.show();
  loadBrief(force === true);
}

function resetScreens() {
  history = [];
  $("log").replaceChildren();
  note("brief", "Loading…");
  for (const t of ["cards", "recipes", "jobs"]) $(t).replaceChildren();
  $("decided").textContent = $("savedmsg").textContent = "";
  pending = 0;
  privacy = night = worried = false;
  timerInfo = methods = null;
  deck.reset();
  skills.reset();
}

function boot() {
  const s = JSON.parse(N.status());
  $("pair").hidden = s.paired;
  $("app").hidden = !s.paired;
  if (s.paired) pairbot.stop(); else pairbot.start();
  $("banner").hidden = true;
  up = false;
  downCode = null;
  attempts = 0;
  clearTimeout(retryTimer);
  retryTimer = 0;
  if (!s.paired) { clearCache(); return; }
  $("s-name").textContent = s.laptopName;
  $("s-host").textContent = s.host;
  $("s-version").textContent = s.version;
  resetScreens();
  show("home");
  renderCache();
  paintBanner();
  gate();
  paintState();
  connect();
}

function unpair() {
  deck.exitMode();
  stopWatch();
  if (current) { const c = current; current = null; c.cancel(); setChatting(false); }
  clearCache();
  N.unpair();
  robot.stop();
  resetScreens();
  boot();
}

// The laptop no longer knows this phone.
function forget() {
  if ($("app").hidden) return;
  unpair();
  $("pairmsg").textContent = explain("unpaired");
}

robot = window.AmritRobot($("robot"));
const pairbot = window.AmritRobot($("pairbot"));
deck = window.AmritDeck({
  N, $, el, button, ask, has, explain, load, save, gate, SPIN,
  up: () => up,
  since: () => epoch,
  asleep() { goDown("asleep"); },
});
skills = window.AmritSkills({
  N, $, el, button, ask, has, load, save, gate,
  toast: (text, bad) => deck.toast(text, bad),
  up: () => up,
  since: () => epoch,
  open: () => show("skills"),
});
$("deckbtn").onclick = () => show("deck");
for (const b of document.querySelectorAll("[data-go]")) b.onclick = () => show(b.dataset.go);

const startPair = (fn) => {
  $("scan").disabled = $("pairgo").disabled = true;
  $("pairmsg").textContent = "Pairing…";
  fn();
};
$("scan").onclick = () => startPair(() => N.scanAndPair());
$("pairgo").onclick = () => {
  const text = $("pairtext").value.trim();
  if (text) startPair(() => N.pairFromText(text));
};
for (const b of document.querySelectorAll("nav button")) b.onclick = () => show(b.dataset.tab);
$("bannerbtn").onclick = retryNow;
$("refresh").onclick = () => { if (up) refreshAll(true); else retryNow(); };
$("inboxrefresh").onclick = () => { $("decided").textContent = ""; if (up) loadInbox(); else retryNow(); };
$("savedrefresh").onclick = () => { if (up) loadSaved(); else retryNow(); };
$("newchat").onclick = newChat;
$("unpair").onclick = () => { if (confirm("Unpair this phone from your laptop?")) unpair(); };

const msg = $("msg");
msg.addEventListener("input", () => {
  msg.style.height = "auto";
  msg.style.height = msg.scrollHeight + 2 + "px";
});
$("composer").addEventListener("submit", (e) => {
  e.preventDefault();
  const text = msg.value.trim();
  if (!text || chatting || !up) return;
  msg.value = "";
  msg.style.height = "auto";
  sendChat(text);
});

document.addEventListener("visibilitychange", () => {
  if ($("app").hidden) return;
  if (document.hidden) { stopWatch(); robot.stop(); deck.pause(); clearTimeout(retryTimer); retryTimer = 0; }
  else {
    deck.resume();
    if (tab === "home") robot.start();
    if (tab === "home" || tab === "skills") skills.render();   // a new day may have begun
    paintBanner();
    if (up) connect(); else retryNow();
  }
});
setInterval(() => { if (!$("app").hidden) paintBanner(); }, 20000);   // keeps "N min ago" current
setInterval(() => { if (!document.hidden && !$("app").hidden && (tab === "home" || tab === "deck")) { if (tab === "home") loadState(); deck.refresh(); } }, 30000);

boot();
})();
