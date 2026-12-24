"use strict";

// ---- the bot's name: picked in Profile, cached so the intro can use it at once ----------
let BOT = "Amrit";
function cleanBot(n) {
  n = String(n || "").replace(/\s+/g, " ").trim().slice(0, 24);
  return /^[\p{L}\p{N}][\p{L}\p{N} .'\-]*$/u.test(n) ? n : "";
}
function applyBot(name) {
  BOT = cleanBot(name) || "Amrit";
  try { localStorage.setItem("botName", BOT); } catch (e) { /* storage off: fine */ }
  document.title = BOT;
  const bw = document.getElementById("brandWord");
  if (bw) bw.textContent = BOT.toUpperCase();
  for (const s of document.querySelectorAll(".botname")) s.textContent = BOT;
  const ask = document.getElementById("askInput"), msg = document.getElementById("input");
  if (ask) { ask.placeholder = `Ask ${BOT} anything`; ask.setAttribute("aria-label", ask.placeholder); }
  if (msg) { msg.placeholder = `Message ${BOT}`; msg.setAttribute("aria-label", msg.placeholder); }
  const h = document.getElementById("introTitle");
  if (h) {
    h.setAttribute("aria-label", BOT);
    const chars = [...BOT.toUpperCase()];
    h.style.setProperty("--n", chars.length);
    h.replaceChildren(...chars.map((c, i) => {
      const s = document.createElement("span");
      s.textContent = c === " " ? "\u00A0" : c;
      s.style.animationDelay = `${(1.55 + i * Math.min(0.07, 0.6 / chars.length)).toFixed(2)}s`;
      return s;
    }));
  }
}
// window.__BOT is put in by the app before this script runs (see panel.py)
try { applyBot(window.__BOT || localStorage.getItem("botName")); } catch (e) { applyBot(window.__BOT || ""); }
window.applyBot = applyBot;
// Amrit app window. Everything from the daemon (mail, web pages, repo text) is untrusted:
// it is put on the page with textContent, or through md(), which escapes before formatting.

let bridge = null;
let rid = 0;
const pending = new Map();
const STREAMING = new Set(["chunk", "event", "heartbeat"]);

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];

function el(tag, props = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v == null || v === false) continue;
    if (k === "class") n.className = v;
    else if (k === "text") n.textContent = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (k === "dataset") Object.assign(n.dataset, v);
    else n.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) if (k != null && k !== false) n.append(k instanceof Node ? k : String(k));
  return n;
}
const icon = (code) => el("i", { "aria-hidden": "true", text: String.fromCodePoint(code) });

function call(method, params, onMsg) {
  const id = String(++rid);
  pending.set(id, onMsg || (() => {}));
  bridge.request(id, method, JSON.stringify(params || {}));
}
const once = (method, params) => new Promise((res) => call(method, params, res));

// ---- tiny, safe markdown ---------------------------------------------------------
function esc(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function inline(s) {
  return s
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>")
    .replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<i class=\"em\">$2</i>")
    .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a data-url="$2">$1</a>')
    .replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g, '$1<a data-url="$2">$2</a>');
}
function md(text) {
  const parts = esc(text).split("```");
  let out = "";
  parts.forEach((part, i) => {
    if (i % 2) { out += "<pre><code>" + part.replace(/^[a-z]*\n/, "") + "</code></pre>"; return; }
    let list = null;
    const close = () => { if (list) { out += `</${list}>`; list = null; } };
    let para = [];
    const flush = () => { if (para.length) { out += "<p>" + inline(para.join("<br>")) + "</p>"; para = []; } };
    for (const line of part.split("\n")) {
      const h = line.match(/^(#{1,4})\s+(.*)/);
      const ul = line.match(/^\s*[-*•]\s+(.*)/);
      const ol = line.match(/^\s*(\d+)[.)]\s+(.*)/);
      if (h) { flush(); close(); out += `<h${h[1].length > 2 ? 4 : 3}>${inline(h[2])}</h${h[1].length > 2 ? 4 : 3}>`; }
      else if (ul || ol) {
        flush();
        const kind = ul ? "ul" : "ol";
        if (list !== kind) {
          close();
          // models often split one numbered list with bullets: keep the numbering going
          out += ol && ol[1] !== "1" ? `<ol start="${ol[1]}">` : `<${kind}>`;
          list = kind;
        }
        out += "<li>" + inline(ul ? ul[1] : ol[2]) + "</li>";
      } else if (!line.trim()) { flush(); close(); }
      else { close(); para.push(line); }
    }
    flush(); close();
  });
  return out;
}

// ---- time helpers ----------------------------------------------------------------------
const clock = (ts) => (ts || "").slice(11, 16);
function daysUntil(iso) {
  if (!iso) return null;
  const d = new Date(iso.slice(0, 10) + "T00:00:00");
  const t = new Date(); t.setHours(0, 0, 0, 0);
  return Math.round((d - t) / 86400000);
}
function relDay(iso) {
  const n = daysUntil(iso);
  if (n == null) return "";
  if (n < 0) return `${-n} day${n === -1 ? "" : "s"} ago`;
  if (n === 0) return "today";
  if (n === 1) return "tomorrow";
  return `in ${n} days`;
}

// ---- tabs ------------------------------------------------------------------------------
const loaded = {};
function showTab(name) {
  for (const t of $$(".tab")) t.setAttribute("aria-selected", t.dataset.tab === name ? "true" : "false");
  for (const v of $$(".view")) v.classList.toggle("on", v.id === "view-" + name);
  localStorage.setItem("tab", name);
  if (name === "inbox") loadInbox();
  if (name === "today") { if (loaded.today) loadJobs(); else loadToday(); }
  if (name === "access") loadAccess();
  if (name === "profile") loadProfile();
  if (name === "vault") loadVault();
  if (name === "skills") loadSkills();
  if (name === "core") { Core.kick(); CoreHud.start(); }
  if (name === "chat") setTimeout(() => $("#input").focus(), 0);
}
window.showTab = showTab;

// ---- live status (sidebar orb + activity strip) -------------------------------------
const WORK = new Set(["user_input", "plan", "tool_call", "tool_result", "file_read", "file_write", "approval_answer", "model_call"]);
const live = { last: 0, start: 0, text: "", state: {} };

function onWork(ev) {
  const now = Date.now();
  if (now - live.last > 4000) live.start = now;
  live.last = now;
  live.type = ev.type;
  live.text = ev.human || ev.summary;
  renderLive();
  const t = $("#thinkingText");
  if (t) t.textContent = live.text;
  const l = $("#todayLoading");
  if (l) l.textContent = live.text + "…";
}
function busy() { return Date.now() - live.last < 4000; }

// ---- web effects -----------------------------------------------------------------
const reduced = matchMedia("(prefers-reduced-motion: reduce)");

function strike() {
  // a run of work finished: a strand of web shoots from the top of the window onto the
  // reactor (or the brand orb) and sticks with a small splat
  if (reduced.matches || document.hidden) return;
  const box = $("#strike");
  const onCore = $("#view-core").classList.contains("on");
  const orb = $("#orb").getBoundingClientRect();
  const [x1, y1] = onCore ? Core.center() : [orb.left + orb.width / 2, orb.top + 4];
  if (onCore) setTimeout(() => Core.flash(), 200);
  const x0 = x1 + 120 + Math.random() * innerWidth * 0.35;
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  for (const cls of ["glow", "core"]) {
    const ln = document.createElementNS(ns, "line");
    ln.setAttribute("x1", x0); ln.setAttribute("y1", -10); ln.setAttribute("x2", x1); ln.setAttribute("y2", y1);
    ln.setAttribute("class", cls);
    svg.append(ln);
  }
  const g = document.createElementNS(ns, "g");
  g.setAttribute("class", "splat");
  g.setAttribute("transform", `translate(${x1},${y1})`);
  for (let k = 0; k < 8; k++) {
    const a = (k / 8) * Math.PI * 2, r = 16 + Math.random() * 6;
    const ln = document.createElementNS(ns, "line");
    ln.setAttribute("x1", 0); ln.setAttribute("y1", 0);
    ln.setAttribute("x2", (Math.cos(a) * r).toFixed(1)); ln.setAttribute("y2", (Math.sin(a) * r).toFixed(1));
    g.append(ln);
  }
  const ring = document.createElementNS(ns, "circle");
  ring.setAttribute("r", 9);
  g.append(ring);
  svg.append(g);
  box.replaceChildren(svg);
  box.classList.remove("on");
  void box.offsetWidth;            // restart the animation
  box.classList.add("on");
  $("#orb").classList.add("struck");
  setTimeout(() => $("#orb").classList.remove("struck"), 600);
}

function pulseBadge() {
  const c = $("#inboxCount");
  c.classList.remove("pulse");
  void c.offsetWidth;
  c.classList.add("pulse");
}
let wasBusy = false;
function renderLive() {
  const b = busy();
  if (wasBusy && !b) strike();      // a run of work just ended
  wasBusy = b;
  const orb = $("#orb");
  orb.classList.toggle("busy", b);
  orb.classList.toggle("needs", !b && (live.state.pending || 0) > 0);
  orb.classList.toggle("offline", live.state.offline === true);
  const s = $("#meStatus");
  s.classList.toggle("busy", b);
  if (live.state.offline) s.textContent = "Daemon not running";
  else if (b) s.textContent = live.text;
  else if (live.state.timer) s.textContent = `Focus · ${fmtLeft(live.state.timer.ends)} left`;
  else if (live.state.pending) s.textContent = `${live.state.pending} waiting for you`;
  else s.textContent = "Ready";
  $("#live").hidden = !b;
  // the reactor and the HUD words follow the same state
  const st = live.state;
  const WORKISH = ["tool_call", "tool_result", "file_read", "file_write", "approval_answer"];
  const m = st.offline ? "off" : b ? (WORKISH.includes(live.type) ? "work" : chatStreaming ? "speak" : "think")
    : (st.pending || 0) > 0 ? "needs" : "standby";
  Core.setMode(m);
  const WORD = { off: "OFFLINE", work: "WORKING", think: "THINKING", speak: "SPEAKING", needs: "NEEDS YOU", standby: "STANDBY" };
  const cw = $("#coreWord");
  cw.textContent = WORD[m];
  cw.className = "core-word" + (m === "needs" ? " gold" : m === "off" ? " off" : "");
  let line = "Web's ready.";
  if (st.offline) line = "The daemon isn't running. Start it from the robot's menu.";
  else if (b) line = live.text;
  else if (st.timer) line = "Focus · " + fmtLeft(st.timer.ends) + " left";
  else if (st.pending) line = st.pending + (st.pending === 1 ? " card" : " cards") + " waiting for your yes or no";
  $("#coreLine").textContent = line;
  const lp = $("#linkPill");
  lp.textContent = st.offline ? "OFFLINE" : st.privacy ? "LOCAL ONLY" : "ONLINE";
  lp.className = "pill-link" + (st.offline ? " off" : st.privacy ? " local" : "");
  if (b) {
    $("#liveText").textContent = live.text;
    $("#liveSecs").textContent = Math.round((Date.now() - live.start) / 1000) + "s";
  }
}
function fmtLeft(ends) {
  const r = Math.max(0, Math.round(ends - Date.now() / 1000));
  return `${String(Math.floor(r / 60)).padStart(2, "0")}:${String(r % 60).padStart(2, "0")}`;
}
setInterval(renderLive, 500);

let setup = null;
function refreshSetup() {
  if (bridge) bridge.setupState((j) => { setup = JSON.parse(j); CoreHud.link(live.state, setup); });
}
function onState(st) {
  live.state = st;
  CoreHud.pending(st.pending || 0);
  CoreHud.link(st, setup);
  const c = $("#inboxCount");
  c.hidden = !st.pending;
  c.textContent = st.pending || "";
  $("#privacy").checked = !!st.privacy;
  const f = $("#focusBtn");
  f.classList.toggle("on", !!st.timer);
  f.lastElementChild.textContent = st.timer ? `Stop focus (${fmtLeft(st.timer.ends)})` : "Focus 25 min";
  renderLive();
}

// ---- activity ---------------------------------------------------------------------------
const STEP_ICON = {
  user_input: 0xE8BD, plan: 0xE8FD, tool_call: 0xE721, tool_result: 0xE73E, model_call: 0xE945,
  file_read: 0xE8A5, file_write: 0xE70F, approval_requested: 0xE715, approval_answer: 0xE8FB,
  notify: 0xE7E7, error: 0xE783, system: 0xE713,
};
const runs = new Map();
let filter = "all";

function runTitle(ev) {
  if (ev.type === "user_input") {
    const m = (ev.summary || "").match(/"(.+)"/);
    return m ? m[1] : "Your message";
  }
  return (ev.human || ev.summary || "").slice(0, 60);
}
function addEvent(ev, animate) {
  const feed = $("#feed");
  $("#feedEmpty")?.remove();
  CoreHud.addLog(ev, animate);
  const key = ev.run_id || "sys-" + (ev.ts || "").slice(0, 13);
  let run = runs.get(key);
  if (!run) {
    const title = el("span", { class: "run-title", text: runTitle(ev) });
    const meta = el("span", { class: "run-meta", text: `${clock(ev.ts)} · ${ev.trigger || ""}` });
    const body = el("div");
    const node = el("div", { class: "run" }, el("div", { class: "run-head" }, title, meta), body);
    run = { node, body, title };
    runs.set(key, run);
    feed.prepend(node);
    while (runs.size > 120) {
      const [k, r] = runs.entries().next().value;
      r.node.remove(); runs.delete(k);
    }
  } else if (ev.type === "user_input") run.title.textContent = runTitle(ev);
  const step = el("div", { class: `step ${ev.type}${animate ? " new" : ""}`, dataset: { type: ev.type, ok: ev.ok === false ? "0" : "1" } },
    icon(ev.ok === false ? 0xE783 : STEP_ICON[ev.type] || 0xE915),
    el("div", { class: "what" },
      el("div", { class: "human", text: ev.human || ev.summary }),
      ev.human && ev.human !== ev.summary ? el("div", { class: "raw", text: ev.summary }) : null),
    el("span", { class: "when", text: (ev.ts || "").slice(11, 19) }));
  run.body.append(step);
  applyFilter(run.node);
}
function applyFilter(node) {
  const nodes = node ? [node] : $$(".run");
  for (const n of nodes) {
    if (filter === "all") { n.hidden = false; for (const s of $$(".step", n)) s.hidden = false; continue; }
    let any = false;
    for (const s of $$(".step", n)) {
      const bad = s.dataset.type === "error" || s.dataset.ok === "0";
      s.hidden = !bad; any = any || bad;
    }
    n.hidden = !any;
  }
}
function onEvent(ev) {
  addEvent(ev, true);
  if (WORK.has(ev.type)) onWork(ev);
  if (ev.type === "approval_requested") {
    onState({ ...live.state, pending: (live.state.pending || 0) + 1 });
    pulseBadge();
  }
}

// ---- chat -------------------------------------------------------------------------------
const history = [];
let chatBusy = false;

function addMsg(role, text) {
  $("#chatEmpty")?.remove();
  const thread = $("#thread");
  let node;
  if (role === "user") node = el("div", { class: "msg user" }, el("div", { class: "bubble", text }));
  else node = el("div", { class: "msg bot" }, el("div", { class: "md" }));
  thread.append(node);
  node.scrollIntoView({ block: "end" });
  return node;
}
let chatStreaming = false;
function send(text) {
  text = text.trim();
  if (!text || chatBusy) return;
  chatBusy = true;
  $("#send").disabled = true;
  history.push({ role: "user", content: text });
  addMsg("user", text);
  const bot = addMsg("bot");
  const body = $(".md", bot);
  body.append(el("div", { class: "thinking" }, el("span", { class: "dotring" }), el("span", { id: "thinkingText", text: "Working on it" })));
  let acc = "";
  call("chat", { messages: history.slice(-24) }, (m) => {
    if (m.type === "chunk") {
      chatStreaming = true;
      Core.pulse();
      acc += m.text;
      body.innerHTML = md(acc);
      body.classList.add("caret");
      bot.scrollIntoView({ block: "end" });
    } else if (m.type === "done" || m.type === "error") {
      body.classList.remove("caret");
      if (m.type === "error") {
        body.replaceChildren(el("p", { class: "warn", text: "Couldn't answer: " + m.message }));
      } else {
        acc = m.text || acc;
        body.innerHTML = md(acc);
        history.push({ role: "assistant", content: acc });
        bot.append(el("div", { class: m.private ? "where local" : "where", text: m.private ? "Answered on this laptop" : "" }));
      }
      chatBusy = false;
      chatStreaming = false;
      $("#send").disabled = !$("#input").value.trim();
      bot.scrollIntoView({ block: "end" });
    }
  });
}
function newChat() {
  if (history.length >= 2) call("chat_end", { messages: history.slice() });
  history.length = 0;
  $("#thread").replaceChildren();
  $("#thread").append(el("div", { class: "empty", text: "New chat. Ask anything." }));
  $("#input").focus();
}

// ---- inbox ------------------------------------------------------------------------------
async function loadInbox() {
  const box = $("#cards");
  if (!box.children.length) box.append(el("div", { class: "skeleton" }), el("div", { class: "skeleton" }));
  const res = await once("inbox", { status: "pending" });
  box.replaceChildren();
  const cards = res.cards || [];
  onState({ ...live.state, pending: cards.length });
  if (!cards.length) {
    box.append(el("div", { class: "empty" },
      el("p", { text: `Nothing waiting for you. ${BOT} looks for hackathons every morning; you can also look now.` }),
      el("button", { class: "btn yes", onclick: runScout, text: "Find hackathons" })));
    return;
  }
  for (const c of cards) box.append(cardNode(c));
}
function field(dl, label, value, cls) {
  if (!value) return;
  dl.append(el("dt", { text: label }), el("dd", { class: cls || null }, value));
}
function cardNode(c) {
  const p = c.payload || {};
  const node = el("article", { class: "card" });
  const top = el("div", { class: "card-top" }, el("h2", { text: c.title }));
  if (c.kind === "hackathon") {
    const pct = Math.max(0, Math.min(100, (c.score || 0) * 10));
    const meter = el("span", { class: "meter" }, el("span"));
    meter.firstChild.style.width = pct + "%";
    top.append(el("span", { class: "fit" }, meter, `fits you ${Math.round(c.score || 0)}/10`));
  }
  node.append(top);
  const dl = el("dl", { class: "facts" });
  const dl_ = p.deadline || p.due;
  if (dl_) {
    const n = daysUntil(dl_);
    field(dl, c.kind === "hackathon" ? "Deadline" : "Due", `${dl_.slice(0, 10)} (${relDay(dl_)})`, n != null && n <= 3 ? "soon" : null);
  }
  field(dl, "Theme", p.theme);
  field(dl, "Where", p.mode || p.location);
  field(dl, "Prize", p.prize);
  field(dl, "Why you", p.why);
  if (p.url && /^https?:\/\//.test(p.url)) field(dl, "Link", el("a", { dataset: { url: p.url }, text: p.url }));
  field(dl, "Found in", p.source);
  node.append(dl);
  const plan = el("div", { class: "plan" }, el("b", { text: "Yes will:" }), el("ul", {}, (c.plan || []).map((s) => el("li", { text: s }))));
  node.append(plan);
  const yes = el("button", { class: "btn yes", text: "Yes, do it" });
  const no = el("button", { class: "btn no", text: "No" });
  const actions = el("div", { class: "actions" }, yes, no);
  node.append(actions);
  const decide = (y) => {
    yes.disabled = no.disabled = true;
    yes.textContent = y ? "Doing it…" : yes.textContent;
    call("decide", { id: c.id, yes: y }, (m) => {
      if (m.type === "error") { actions.replaceWith(el("div", { class: "result bad", text: m.message })); return; }
      if (!y) { actions.replaceWith(el("div", { class: "status-tag", text: "Declined. It won't come back." })); return; }
      const res = el("div", { class: "result" }, el("div", { class: "status-tag", text: m.status === "done" ? "All done" : m.status === "partial" ? "Partly done" : "Didn't work" }));
      for (const part of (m.result || "").split("; ").filter(Boolean)) {
        const bad = part.startsWith("FAILED");
        res.append(el("div", { class: bad ? "bad" : "ok" }, icon(bad ? 0xE711 : 0xE73E), el("span", { text: part.replace(/^FAILED /, "") })));
      }
      actions.replaceWith(res);
      onState({ ...live.state, pending: Math.max(0, (live.state.pending || 1) - 1) });
    });
  };
  yes.addEventListener("click", () => decide(true));
  no.addEventListener("click", () => decide(false));
  return node;
}
function runScout() {
  const b = $("#scoutBtn");
  b.disabled = true;
  b.lastChild.textContent = "Looking…";
  call("scout", {}, (m) => {
    if (m.type === "done" || m.type === "error") {
      b.disabled = false;
      b.lastChild.textContent = "Find hackathons";
      loadInbox();
    }
  });
}

// ---- today ------------------------------------------------------------------------------
function block(title, ...kids) { return el("section", { class: "block" }, el("h3", { text: title }), ...kids); }
function problem(res, fix) {
  return el("div", { class: "note" }, el("p", { text: res.error || "Not available." }), fix || null);
}
async function loadToday(force) {
  loaded.today = true;
  const box = $("#today");
  const d = new Date();
  $("#todayTitle").textContent = d.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });
  $("#todaySub").textContent = "Your calendar, tasks, LeetCode and GitHub in one place.";
  box.replaceChildren(el("p", { class: "note", id: "todayLoading", text: "Fetching your day…" }),
    el("div", { class: "skeleton" }), el("div", { class: "skeleton" }), el("div", { class: "skeleton" }));
  const [res, setup] = await Promise.all([once("brief", { force: !!force }), new Promise((r) => bridge.setupState((s) => r(JSON.parse(s))))]);
  box.replaceChildren();
  if (res.type === "error") { box.append(problem({ error: res.message }), jobsBlock()); loadJobs(); return; }
  const b = res.data;
  CoreHud.today(b);
  const google = (r) => {
    if (r.ok) return null;
    if (!setup.google_client) return el("p", { class: "note", text: "Connect Google to see this: save your OAuth client file as .amrit\\credentials.json in your user folder, then press Connect." });
    return el("button", { class: "btn no", text: "Connect Google", onclick: () => { bridge.googleLogin(); setTimeout(() => call("google_changed", {}, refreshSetup), 30000); } });
  };
  const left = el("div"), right = el("div");

  // calendar
  const cal = b.calendar;
  left.append(block("Calendar", cal.ok
    ? (cal.data.length ? el("ul", { class: "list" }, cal.data.map((e) => el("li", {}, el("span", { class: "t", text: e.all_day ? "all day" : (e.start || "").slice(11, 16) }), el("span", { text: e.summary }))))
      : el("p", { class: "note", text: "Nothing on your calendar today." }))
    : problem(cal, google(cal))));

  // tasks
  const tk = b.tasks;
  left.append(block("Tasks", tk.ok
    ? (tk.data.length ? el("ul", { class: "list" }, tk.data.slice(0, 12).map((t) => {
        const n = daysUntil(t.due);
        return el("li", {}, el("span", { class: "t" + (n != null && n < 0 ? " warn" : ""), text: t.due ? relDay(t.due) : "" }), el("span", { text: t.title }));
      })) : el("p", { class: "note", text: "No open tasks." }))
    : problem(tk, google(tk))));

  // mail
  const ml = b.mail;
  left.append(block("Mail worth a look", ml.ok
    ? (ml.data.length ? el("ul", { class: "list" }, ml.data.slice(0, 6).map((m) => el("li", {}, el("span", { class: "t", text: (m.from || "").replace(/<.*>/, "").trim().slice(0, 18) }), el("span", { text: m.subject }))))
      : el("p", { class: "note", text: "No important unread mail." }))
    : problem(ml, google(ml))));

  // leetcode: the one big number on the page
  const lc = b.leetcode;
  if (lc.ok) {
    const [prof, pick] = lc.data;
    const total = Object.entries(prof.solved || {}).find(([k]) => k === "All")?.[1] ?? "";
    const s = block("LeetCode",
      el("div", { class: "streak" }, el("span", { class: "n", text: prof.streak }), el("span", { class: "lbl", text: `day streak · ${total} solved` + (prof.submitted_today ? " · done today" : "") })));
    if (!prof.submitted_today) s.append(el("p", { class: "note soon", text: "Nothing submitted today yet. Keep the streak going." }));
    if (pick) s.append(el("div", { class: "pick" }, el("a", { dataset: { url: pick.url }, text: pick.title }), el("div", { class: "note", text: `${pick.difficulty} · ${pick.topic} · ${pick.acceptance}% acceptance` })));
    right.append(s);
  } else right.append(block("LeetCode", problem(lc)));

  // github
  const gh = b.github;
  if (gh.ok) {
    const g = gh.data, items = [];
    for (const r of g.failing_ci || []) items.push(el("li", {}, el("span", { class: "t warn", text: "CI failing" }), el("span", { text: r })));
    for (const p of g.review_requests || []) items.push(el("li", {}, el("span", { class: "t", text: "review" }), el("a", { dataset: { url: p.url }, text: `${p.repo}#${p.number} ${p.title}` })));
    for (const p of g.my_open_prs || []) items.push(el("li", {}, el("span", { class: "t" + (p.forgotten ? " warn" : ""), text: p.forgotten ? "stale PR" : "your PR" }), el("a", { dataset: { url: p.url }, text: `${p.repo}#${p.number} ${p.title}` })));
    for (const i of g.assigned_issues || []) items.push(el("li", {}, el("span", { class: "t", text: "issue" }), el("a", { dataset: { url: i.url }, text: `${i.repo}#${i.number} ${i.title}` })));
    right.append(block("GitHub", items.length ? el("ul", { class: "list" }, items) : el("p", { class: "note", text: "All clear: no failing CI, PRs or assigned issues." })));
  } else right.append(block("GitHub", problem(gh)));

  box.append(el("div", { class: "today-grid" }, left, right));
  box.prepend(morningBlock());
  loadMorning(false);
  box.append(jobsBlock());
  loadJobs();
}

// ---- recurring jobs (text set with textContent only) -------------------------------------
function jobsBlock() {
  return block("Recurring jobs", el("div", { id: "jobsBody" }));
}
async function loadJobs() {
  const res = await once("job_list", {});
  const body = $("#jobsBody");
  if (!body) return;
  if (res.type === "error") { body.replaceChildren(el("p", { class: "note", text: res.message })); return; }
  if (!res.jobs.length) {
    body.replaceChildren(el("p", { class: "note", text: 'No jobs yet. Try: amrit job add "weekdays 08:00" --recipe <name>' }));
    return;
  }
  body.replaceChildren(el("ul", { class: "jobs" }, res.jobs.map(jobRow)));
  if (!res.enabled) body.append(el("p", { class: "note", text: "The schedule is off ([jobs] enabled = false)." }));
}
function jobRow(j) {
  const next = j.paused ? "paused" : "next " + new Date(j.next_run * 1000).toLocaleString(undefined, { weekday: "short", hour: "2-digit", minute: "2-digit" });
  const out = el("div", { class: "note job-out" });
  const toggle = el("button", { class: "btn no", text: j.paused ? "Resume" : "Pause" });
  toggle.addEventListener("click", () => call(j.paused ? "job_resume" : "job_pause", { id: j.id }, loadJobs));
  const run = el("button", { class: "btn no", text: "Run now" });
  run.addEventListener("click", () => {
    run.disabled = true;
    out.textContent = "Running…";
    call("job_run", { id: j.id }, (m) => {
      if (m.type !== "done" && m.type !== "error") return;
      run.disabled = false;
      out.textContent = m.type === "done" ? m.text : m.message;
    });
  });
  return el("li", {},
    el("div", { class: "job-row" },
      el("div", { class: "job-text" }, el("div", { text: j.title }),
        el("div", { class: "note", text: `${j.describe} · ${next}` + (j.last_ok === false ? " · last run failed" : "") })),
      toggle, run),
    out);
}

// ---- morning drop: hackathons, tech news, insights (text set with textContent only) -----
function morningBlock() {
  const again = el("button", { class: "btn no", text: "Refresh" });
  again.addEventListener("click", () => loadMorning(true));
  const s = block("Morning drop", el("div", { id: "morningBody" }, el("div", { class: "skeleton" })));
  s.querySelector("h3").append(" ", again);
  return s;
}
function linkLines(text) {
  // "• headline — why" then "  https://…": the URL becomes a link, everything stays text
  const ul = el("ul", { class: "list" });
  let li = null;
  for (const raw of (text || "").split("\n")) {
    const line = raw.trim();
    if (!line) continue;
    if (/^https?:\/\//.test(line) && li) { li.append(" ", el("a", { dataset: { url: line }, text: "open" })); continue; }
    li = el("li", {}, el("span", { text: line.replace(/^•\s*/, "") }));
    ul.append(li);
  }
  return ul;
}
async function loadMorning(force) {
  const body = $("#morningBody");
  if (!body) return;
  if (force) body.replaceChildren(el("p", { class: "note", text: "Building today's drop…" }));
  const res = await once("morning", { force: !!force });
  if (res.type !== "morning") { body.replaceChildren(problem({ error: res.message })); return; }
  const d = res.data, out = [];
  if (d.note) out.push(el("p", { class: "note", text: d.note }));
  const h = d.hackathons;
  if (h && h.top && h.top.length) {
    out.push(el("h4", { text: (h.cards || []).length ? `Hackathons · ${h.cards.length} new in Inbox` : "Hackathons" }));
    out.push(el("ul", { class: "list" }, h.top.map((x) => el("li", {},
      el("span", { class: "t" + (x.days_left <= 7 ? " warn" : ""), text: `${x.days_left}d` }),
      el("a", { dataset: { url: x.url }, text: x.name }),
      el("span", { class: "note", text: " " + [x.source, x.mode, x.prize, x.registrations ? `${x.registrations} joined` : ""].filter(Boolean).join(" · ") })))));
    if (h.countdown && h.countdown.length)
      out.push(el("p", { class: "note soon", text: "Yours: " + h.countdown.map((c) => `${c.name} ${c.days_left}d`).join(", ") }));
  }
  if (d.news && d.news.text) { out.push(el("h4", { text: "Tech news" })); out.push(linkLines(d.news.text)); }
  if (d.insights && d.insights.length) {
    out.push(el("h4", { text: "Insights" }));
    out.push(el("ul", { class: "list" }, d.insights.map((x) => el("li", {}, el("span", { text: x })))));
  }
  out.push(el("p", { class: "note", text: "Made " + (d.made_at || "").slice(11, 16) + ". Sent to your phone every morning at 8." }));
  body.replaceChildren(...out);
}

// ---- access ---------------------------------------------------------------------------
const SCOPE_WORDS = {
  "https://www.googleapis.com/auth/gmail.readonly": "Read your Gmail",
  "https://www.googleapis.com/auth/gmail.compose": "Write Gmail drafts, only after your Yes (Google's permission would also allow sending; it never sends)",
  "https://www.googleapis.com/auth/calendar.events": "Add calendar events, only after your Yes",
  "https://www.googleapis.com/auth/tasks": "Read your tasks and add new ones after your Yes",
};
function grant(title, why, state, cls) {
  return el("div", { class: "grant" }, el("b", { text: title }), el("span", { class: "why", text: why }),
    typeof state === "string" ? el("span", { class: "state " + (cls || ""), text: state }) : state);
}
const usable = (ks) => ks.filter((k) => k.available).length;

function localSwitch(on) {
  const b = el("button", { class: "btn " + (on ? "no" : "yes"), text: on ? "Turn off" : "Turn on" });
  b.addEventListener("click", () => {
    b.disabled = true;
    b.textContent = on ? "Freeing RAM…" : "Turning on…";
    call("local", { on: !on }, () => loadAccess());
  });
  return el("span", { class: "state " + (on ? "on" : "") }, on ? "on " : "off ", b);
}

async function loadAccess() {
  if (!bridge) return;            // the channel calls showTab again once it is up
  const box = $("#access");
  box.replaceChildren(el("div", { class: "skeleton" }), el("div", { class: "skeleton" }));
  const res = await once("access", {});
  box.replaceChildren();
  if (res.type !== "access") { box.append(problem({ error: res.message })); return; }
  const a = res.access;

  const ai = block("AI models");
  ai.append(
    grant("Groq", a.privacy ? "Off while Local only is on" : "Chat and quick answers (your messages are sent to Groq)",
      `${usable(a.models.groq)} key${usable(a.models.groq) === 1 ? "" : "s"}`, a.privacy ? "" : "on"),
    grant("Gemini", a.privacy ? "Off while Local only is on" : "Backup when Groq is busy",
      `${usable(a.models.gemini)} key${usable(a.models.gemini) === 1 ? "" : "s"}`, a.privacy ? "" : "on"),
    grant(`Local model (${a.models.local})`,
      a.models.local_on ? "Runs on this laptop. Files, mail and private chats stay here. Uses RAM while busy, frees it after 2 min."
        : "Off: no RAM used. Chat uses the cloud; mail, file and private questions are refused until you turn it on.",
      localSwitch(a.models.local_on)),
    grant("Local only", a.privacy_forced ? "Turned on in config.toml" : "Everything stays on this laptop: no cloud AI, no web search",
      a.privacy ? "on" : "off", a.privacy ? "gold" : ""));
  box.append(ai);

  const g = block("Google");
  if (a.google.connected) {
    const off = el("button", { class: "btn no", text: "Disconnect" });
    off.addEventListener("click", () => {
      off.disabled = true;
      call("google_logout", {}, () => { loaded.today = false; loadAccess(); });
    });
    g.append(grant("Signed in", "Saved in Windows Credential Manager. Disconnect forgets it on this laptop.", off));
    for (const s of a.google.scopes) g.append(grant(SCOPE_WORDS[s] || s, "", "allowed", "on"));
    g.append(el("p", { class: "note" }, "To remove the permission at Google too, open ",
      el("a", { dataset: { url: "https://myaccount.google.com/permissions" }, text: "your Google account permissions" }), "."));
  } else {
    g.append(grant("Not connected", a.google.client_file ? "Run: amrit google login" : "Needs your OAuth client file in .amrit\\credentials.json", "off"));
  }
  box.append(g);

  const o = block("Other services");
  o.append(
    grant("GitHub", "Reads your repos, PRs, issues and CI. Creates nothing.", usable(a.github) ? "token saved" : "off", usable(a.github) ? "on" : ""),
    grant("LeetCode", a.leetcode ? `Public profile of ${a.leetcode}. No login.` : "No username set", a.leetcode ? "public" : "off", a.leetcode ? "on" : ""),
    grant("Web search", a.privacy ? "Skipped while Local only is on" : "Hackathon search with Tavily or Brave (fixed search words, not your messages)",
      `${usable(a.search.tavily) + usable(a.search.brave)} keys`, a.privacy ? "" : "on"),
    grant("Phone (ntfy)", a.phone.ntfy ? (a.phone.approvals ? "Alerts and Yes/No buttons" : "Alerts only") : "Set ntfy_topic in config.toml",
      a.phone.ntfy ? "on" : "off", a.phone.ntfy ? "on" : ""));
  box.append(o);

  const f = block("Your files");
  f.append(
    grant(`Folders ${BOT} may search`, a.files.roots.join(", "), "read only", "on"),
    grant("File text to cloud AI", a.files.cloud_snippets ? "Allowed in config.toml" : "Never: file text only goes to the local model",
      a.files.cloud_snippets ? "allowed" : "blocked", a.files.cloud_snippets ? "gold" : "on"),
    el("p", { class: "note", text: "Keys, .env files, SSH keys and password stores are skipped even inside these folders." }));
  box.append(f);
}

// ---- wiring -----------------------------------------------------------------------------
function wire() {
  for (const t of $$(".tab")) t.addEventListener("click", () => showTab(t.dataset.tab));
  for (const c of $$("[data-filter]")) c.addEventListener("click", () => {
    filter = c.dataset.filter;
    for (const x of $$("[data-filter]")) x.setAttribute("aria-pressed", x === c ? "true" : "false");
    applyFilter();
  });
  const input = $("#input");
  const grow = () => { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, 160) + "px"; $("#send").disabled = chatBusy || !input.value.trim(); };
  input.addEventListener("input", grow);
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("#composer").requestSubmit(); }
  });
  $("#composer").addEventListener("submit", (e) => { e.preventDefault(); const v = input.value; input.value = ""; grow(); send(v); });
  for (const p of $$(".suggest .pill")) p.addEventListener("click", () => send(p.textContent));
  $("#newChat").addEventListener("click", newChat);
  $("#scoutBtn").addEventListener("click", runScout);
  $("#refreshToday").addEventListener("click", () => loadToday(true));
  $("#refreshAccess").addEventListener("click", loadAccess);
  for (const b of $$("[data-go]")) b.addEventListener("click", () => showTab(b.dataset.go));
  $("#ask").addEventListener("submit", (e) => {
    e.preventDefault();
    const v = $("#askInput").value.trim();
    if (!v) return;
    $("#askInput").value = "";
    showTab("chat");
    send(v);
  });
  wireProfile();
  wireVault();
  wireSkills();
  $("#privacy").addEventListener("change", (e) => call("privacy", { on: e.target.checked }, () => {
    if ($("#view-access").classList.contains("on")) loadAccess();
  }));
  $("#focusBtn").addEventListener("click", () => {
    if (live.state.timer) call("timer", { action: "stop" });
    else call("timer", { action: "start", minutes: 25, label: "Focus", focus: true, by: "robot" });
  });
  document.addEventListener("click", (e) => {
    const a = e.target.closest("[data-url]");
    if (a) { e.preventDefault(); bridge.openUrl(a.dataset.url); }
  });
  grow();
}

new QWebChannel(qt.webChannelTransport, (ch) => {
  bridge = ch.objects.amrit;
  bridge.reply.connect((id, json) => {
    const cb = pending.get(id);
    if (!cb) return;
    const m = JSON.parse(json);
    if (!STREAMING.has(m.type)) pending.delete(id);
    if (m.type !== "heartbeat") cb(m);
  });
  bridge.event.connect((j) => onEvent(JSON.parse(j)));
  bridge.state.connect((j) => onState(JSON.parse(j)));
  wire();
  bridge.backlog((j) => {
    const evs = JSON.parse(j);
    if (!evs.length) $("#feed").append(el("div", { class: "empty", id: "feedEmpty", text: `Nothing yet. When ${BOT} works, each step shows up here live.` }));
    for (const ev of evs) addEvent(ev, false);
  });
  refreshSetup();
  showTab(window.wantTab || localStorage.getItem("tab") || "core");
  // a cold brief takes several seconds (GitHub, LeetCode): start it now so Today is ready
  setTimeout(() => { if (!loaded.today) loadToday(); }, 1200);
});
