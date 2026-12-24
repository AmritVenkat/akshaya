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
  unreachable: "Laptop not reachable — is Tailscale on and Amrit running?",
  "local-only": "Local-only mode is on",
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
  asleep: "Laptop is asleep. Wake it, then tap Retry.",
};
const explain = (code) => ERRORS[code] || `Something went wrong (${code}).`;

// ---- bridge ----------------------------------------------------------------------------

const calls = new Map();   // callId -> {onMsg, done}
let nextId = 1;

function open(start, onMsg, timeoutMs) {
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
      showError("timeout");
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
    if (error !== "cancelled") {
      if (error) showError(error);
      else clearError();
    }
    c.done(error);
  },
  onPair(error) {
    $("scan").disabled = $("pairgo").disabled = false;
    if (error === "cancelled") { $("pairmsg").textContent = ""; return; }
    if (error) { $("pairmsg").textContent = explain(error); return; }
    $("pairtext").value = "";
    $("pairmsg").textContent = "";
    boot();
  },
  onKey(key) { deck.onKey(key); },
  back() {
    if (deck.exitMode()) return true;
    if ($("app").hidden || tab === "home") return false;
    show("home");
    return true;
  },
};

// ---- state and banners -----------------------------------------------------------------

let tab = "home", online = null, privacy = false, pending = 0, night = false, worried = false;
let timerInfo = null, chatting = false, methods = null, robot = null, deck = null;

const has = (m) => !methods || methods.includes(m);

function showError(code) {
  if (code === "unreachable" || code === "timeout") online = false;
  if (code === "local-only") { online = true; privacy = true; }
  $("bannertext").textContent = explain(code);
  const again = code === "unpaired";
  if (again) deck.exitMode();   // the banner sits under the full-screen modes
  $("bannerbtn").textContent = again ? "Pair again" : "Retry";
  $("bannerbtn").onclick = again ? unpair : () => refresh(true);
  $("banner").hidden = false;
  paintState();
}

function clearError() {
  online = true;
  $("banner").hidden = true;
}

function mood() {
  if (online === false) return "asleep";
  if (chatting) return "thinking";
  if (pending > 0) return "needs_you";
  if (worried) return "worried";
  return night ? "asleep" : "idle";
}

let happyUntil = 0;
function paintState() {
  const pills = [el("span", "pill " + (online ? "on" : "off"), online === null ? "connecting…" : online ? "online" : "offline")];
  if (privacy) pills.push(el("span", "pill gold", "local-only"));
  pills.push(el("span", "pill" + (pending ? " gold" : ""), `${pending} card${pending === 1 ? "" : "s"} waiting`));
  if (timerInfo) pills.push(el("span", "pill on", `${timerInfo.label || "Timer"} ${Math.ceil((timerInfo.remaining_s || 0) / 60)} min`));
  $("pills").replaceChildren(...pills);
  $("badge").hidden = !pending;
  $("badge").textContent = pending > 99 ? "99" : String(pending);
  if (robot) robot.set(Date.now() < happyUntil ? "happy" : mood(), { offline: online === false, privacy, badge: 0 });
}

function happy() {
  happyUntil = Date.now() + 2500;
  paintState();
  setTimeout(paintState, 2600);
}

// ---- home ------------------------------------------------------------------------------

async function loadState() {
  try {
    const s = await ask("robot_state", {}, 20000);
    pending = s.pending || 0;
    privacy = !!s.privacy;
    night = !!s.night;
    worried = !!s.worried;
    timerInfo = s.timer || null;
  } catch (e) { /* the banner already says why */ }
  paintState();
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

async function loadBrief(force) {
  if (briefBusy || !has("brief")) return;
  briefBusy = true;
  const box = $("brief");
  try {
    const b = (await ask("brief", force ? { force: true } : {}, 90000)).data || {};
    const parts = [
      briefPart("Calendar", b.calendar, (d) => d.map((e) => `${when(e.start)}  ${e.summary}`)),
      briefPart("Tasks", b.tasks, (d) => d.map((t) => t.title + (t.due ? ` (due ${t.due.slice(0, 10)})` : ""))),
      briefPart("Important mail", b.mail, (d) => d.map((m) => `${m.from.split("<")[0].trim()}: ${m.subject}`)),
      briefPart("LeetCode", b.leetcode, (d) => [`Streak ${d.streak} days, ${d.submitted_today} submitted today`]),
    ].filter(Boolean);
    box.className = "";
    box.replaceChildren(...parts);
  } catch (e) {
    box.className = "muted";
    box.textContent = e.message;
  }
  briefBusy = false;
}

// Live events: the robot reacts and the card count stays current.
let watching = null;
function startWatch() {
  if (watching || !has("watch") || document.hidden) return;
  watching = stream("watch", { human: true, backlog: 0 }, (m) => {
    if (m.type !== "event") return;
    const ev = m.event || {};
    if (ev.type === "agent_hook" && ev.data) {
      if (ev.data.event === "Stop") robot.strike();
      if (ev.data.event === "Notification") robot.shield();
    }
    if (ev.type === "approval_requested" || ev.type === "approval_answer") {
      loadState();
      if (tab === "inbox") loadInbox();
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
  const box = bubble("bot", "…");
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
  $("sendbtn").disabled = on;
  paintState();
}

async function sendChat(text) {
  bubble("user", text);
  history.push({ role: "user", content: text });
  const reply = await answer("chat", { messages: fitting(history) });
  if (reply === null) {
    if (history.length && history[history.length - 1].role === "user") history.pop();
  } else history.push({ role: "assistant", content: reply });
}

function newChat() {
  const old = history;
  history = [];
  if (current) { const c = current; current = null; c.cancel(); setChatting(false); }
  $("log").replaceChildren();
  if (old.length > 1 && has("chat_end")) ask("chat_end", { messages: fitting(old) }, 120000).catch(() => {});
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
    for (const b of actions.children) b.disabled = true;
    try {
      const r = await ask("decide", { id: card.id, yes }, 120000);
      $("decided").textContent = `${card.title}: ${r.status || (yes ? "done" : "rejected")}. ${r.result || ""}`;
      if (yes && r.status !== "failed") happy();
    } catch (e) {
      $("decided").textContent = e.message;
    }
    await loadInbox();
    loadState();
  };
  actions.append(button("Yes", "primary", () => decide(true)), button("No", "", () => decide(false)));
  box.append(actions);
  return box;
}

async function loadInbox() {
  try {
    const cards = (await ask("inbox", {}, 30000)).cards || [];
    pending = cards.length;
    $("cards").replaceChildren(...(cards.length ? cards.map(cardView) : [el("p", "muted center-text", "No cards waiting. All clear.")]));
  } catch (e) {
    $("cards").replaceChildren(el("p", "muted", e.message));
  }
  paintState();
}

// ---- recipes and jobs ------------------------------------------------------------------

function runInChat(label, method, params) {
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

async function loadList(method, key, target, view, empty) {
  if (!has(method)) { $(target).replaceChildren(el("p", "muted", "Not available from the phone.")); return; }
  try {
    const items = (await ask(method, {}, 30000))[key] || [];
    $(target).replaceChildren(...(items.length ? items.map(view) : [el("p", "muted", empty)]));
  } catch (e) {
    $(target).replaceChildren(el("p", "muted", e.message));
  }
}

function loadSaved() {
  $("savedmsg").textContent = "";
  loadList("recipe_list", "recipes", "recipes", (r) =>
    savedCard(r.title || r.name, [r.prompt || ""], [
      button("Run now", "primary", () => runInChat(`Run recipe “${r.title || r.name}”`, "recipe_run", { name: r.name })),
    ]), "No saved recipes yet.");
  loadList("job_list", "jobs", "jobs", (j) => {
    const next = j.paused ? "paused" : j.next_run ? "next " + new Date(j.next_run * 1000).toLocaleString() : "not scheduled";
    return savedCard(j.title, [j.describe || "", next], [
      button("Run now", "primary", () => runInChat(`Run job “${j.title}”`, "job_run", { id: j.id })),
      button(j.paused ? "Resume" : "Pause", "", async (e) => {
        e.target.disabled = true;
        try {
          await ask(j.paused ? "job_resume" : "job_pause", { id: j.id }, 30000);
          loadSaved();
        } catch (err) {
          $("savedmsg").textContent = err.message;
          e.target.disabled = false;
        }
      }),
    ]);
  }, "No recurring jobs.");
}

// ---- navigation and start --------------------------------------------------------------

function show(name) {
  tab = name;
  for (const s of document.querySelectorAll(".screen")) s.hidden = s.id !== name;
  for (const b of document.querySelectorAll("nav button")) {
    if (b.dataset.tab === name) b.setAttribute("aria-current", "page");
    else b.removeAttribute("aria-current");
  }
  if (name === "home") { robot.start(); loadState(); }
  else robot.stop();
  if (name === "inbox") loadInbox();
  if (name === "saved") loadSaved();
  if (name === "deck") deck.show();
}

async function loadMethods() {
  const c = open((id) => N.methods(id), (m) => { if (Array.isArray(m.methods)) methods = m.methods; }, 20000);
  return c.promise;
}

async function refresh(force) {
  if (await loadMethods()) return;   // the banner already says why
  startWatch();
  await loadState();
  if (tab === "inbox") loadInbox();
  if (tab === "saved") loadSaved();
  if (tab === "deck") deck.show();
  loadBrief(force);
}

function boot() {
  const s = JSON.parse(N.status());
  $("pair").hidden = s.paired;
  $("app").hidden = !s.paired;
  $("banner").hidden = true;
  if (!s.paired) return;
  $("s-name").textContent = s.laptopName;
  $("s-host").textContent = s.host;
  $("s-version").textContent = s.version;
  online = null;
  methods = null;
  show("home");
  refresh(false);
}

function unpair() {
  deck.exitMode();
  stopWatch();
  N.unpair();
  history = [];
  newChat();
  robot.stop();
  $("banner").hidden = true;
  $("brief").textContent = "Loading…";
  $("cards").replaceChildren();
  $("recipes").replaceChildren();
  $("jobs").replaceChildren();
  pending = 0;
  boot();
}

robot = window.AmritRobot($("robot"));
deck = window.AmritDeck({
  N, $, el, button, ask, has, explain,
  asleep() { stopWatch(); showError("asleep"); online = false; paintState(); },
});
$("gear").onclick = () => show("settings");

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
$("refresh").onclick = () => refresh(true);
$("inboxrefresh").onclick = () => { $("decided").textContent = ""; loadInbox(); };
$("savedrefresh").onclick = loadSaved;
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
  if (!text || chatting) return;
  msg.value = "";
  msg.style.height = "auto";
  sendChat(text);
});

document.addEventListener("visibilitychange", () => {
  if ($("app").hidden) return;
  if (document.hidden) { stopWatch(); robot.stop(); deck.pause(); }
  else {
    deck.resume();
    if (tab === "home") robot.start();
    refresh(false);
  }
});
setInterval(() => { if (!document.hidden && !$("app").hidden && tab === "home") loadState(); }, 30000);

boot();
})();
