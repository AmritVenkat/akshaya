// Skills: the learning tracker (docs/SKILLS.md). Streak, heatmap, charts, skill cards and the
// details sheet. Laptop text goes in with textContent only; charts are hand-made SVG.
"use strict";
window.AmritSkills = ({ N, $, el, button, ask, has, load, save, gate, toast, up, since, open }) => {
const NS = "http://www.w3.org/2000/svg";
const svg = (tag, attrs = {}, text) => {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (text !== undefined) e.textContent = String(text);
  return e;
};
const FLAME = `<svg class="flame" viewBox="0 0 120 120" aria-hidden="true">
<path class="boom" d="M60 2l9 22 19-15-2 25 25-4-15 19 22 11-22 9 15 20-25-3 2 25-19-15-9 22-9-22-19 15 2-25-25 3 15-20L2 60l22-11L9 30l25 4-2-25 19 15z"/>
<g class="fire"><path class="out" d="M62 20c3 18 24 26 24 50 0 18-12 30-27 30S33 89 33 72c0-13 7-20 12-27 1 8 4 12 9 14-3-16 0-28 8-39z"/>
<path class="in" d="M60 58c2 10 14 14 14 27 0 9-6 15-14 15s-14-6-14-14c0-10 11-15 14-28z"/></g></svg>`;

const STATUS = { learning: "Learning", planned: "Planned", paused: "Paused", done: "Done" };
const ORDER = { learning: 0, planned: 1, paused: 2, done: 3 };
const WHEEL = ["#E62A3B", "#4FA3FF", "#FFC83D", "#3FD68B", "#B57BFF", "#8A96C0"];

let data = null, dataAt = 0;
let sheet = null;       // null | { add: true } | { id }
let sheetSig = "";
let custom = null;      // skill id whose "custom minutes" form is open
let picked = null;      // heatmap date tapped

const list = (v) => (Array.isArray(v) ? v.filter((x) => x && typeof x === "object") : []);
const num = (v) => Math.max(0, Number(v) || 0);
const two = (n) => String(n).padStart(2, "0");
const iso = (d) => `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}`;
const today = () => iso(new Date());
const daysAgo = (n) => { const d = new Date(); d.setDate(d.getDate() - n); return iso(d); };
const parse = (s) => {
  const m = /^(\d{4})-(\d\d)-(\d\d)/.exec(String(s || ""));
  return m ? new Date(+m[1], m[2] - 1, +m[3]) : null;
};
const day = (s, opts = { weekday: "short", day: "numeric", month: "short" }) => {
  const d = parse(s);
  return d ? d.toLocaleDateString("en-GB", opts) : String(s || "");
};
const mins = (m) => {
  const n = Math.round(num(m));
  if (n < 60) return `${n} min`;
  return n % 60 ? `${Math.floor(n / 60)} h ${n % 60} m` : `${n / 60} h`;
};
// Saved data from an earlier day must not claim anything about today.
const fresh = () => new Date(dataAt).toDateString() === new Date().toDateString();
const skills = () => list(data && data.skills).slice().sort((a, b) => (ORDER[a.status] ?? 9) - (ORDER[b.status] ?? 9));
const stats = () => (data && data.stats) || {};
const staleIds = () => new Set(list(stats().stale).map((s) => s.id));
const late = (s, stale) => stale.has(s.id) || num(s.days?.since_planned) > 0 || Number(s.days?.to_target) < 0;

// ---- talking to the laptop -------------------------------------------------------------

/** Sends one change, then reloads. Nothing is queued: offline it only says so. */
async function change(btn, method, params, done, timeout = 30000) {
  if (!up()) { toast("Needs the laptop — reconnecting…", true); return false; }
  if (btn) { btn.dataset.busy = "1"; btn.disabled = true; }
  let ok = false;
  try {
    await ask(method, params, timeout);
    ok = true;
    if (done) toast(done);
  } catch (e) {
    toast(e.message, true);
  }
  if (btn) delete btn.dataset.busy;
  if (ok) await refresh();
  gate();
  return ok;
}

async function refresh() {
  if (!has("skill_list")) { render(); return; }
  if (!up()) return;
  const at = since();
  try {
    const r = await ask("skill_list", {}, 30000);
    if (at !== since()) return;
    const next = { skills: list(r.skills), stats: r.stats || {} };
    save("skills", next, at);
    apply(next);
  } catch (e) {
    if (at === since() && !data) message(e.message);
  }
}

function apply(next, at = Date.now()) {
  data = next;
  dataAt = at;
  render();
}

function restore() {
  const saved = load("skills");
  if (!saved) return;
  try { apply(saved.data, saved.at); } catch { /* damaged entry: skip it */ }
}

function message(text) {
  $("skillsbody").replaceChildren(el("p", "muted center-text", text));
}

function reset() {
  data = null;
  dataAt = 0;
  custom = picked = null;
  closeSheet();
  $("skillsbody").replaceChildren();
  $("learnhome").hidden = true;
}

// ---- screen ----------------------------------------------------------------------------

function render() {
  paintHome();
  if (!has("skill_list")) {
    message("Update Amrit on the laptop to use Skills.");
    $("skilladd").hidden = true;
    return;
  }
  $("skilladd").hidden = false;
  if (!data) return;
  const body = $("skillsbody");
  // A background reload must not wipe minutes being typed.
  if (body.contains(document.activeElement) && document.activeElement.tagName === "INPUT") return;
  const all = skills();
  const old = body.querySelector(".heatscroll");
  const scroll = old && old.clientWidth ? old.scrollLeft : null;   // never laid out: show today
  if (!all.length) {
    body.replaceChildren(emptyState());
  } else {
    const stale = staleIds();
    body.replaceChildren(
      streakHero(), totals(),
      panel("Your skills", ...all.map((s) => skillCard(s, stale))),
      panel("Last 26 weeks", ...heatmap()),
      panel("Last 14 days", bars()),
      panel("This week by skill", donut()),
    );
    body.querySelector(".heatscroll").scrollLeft = scroll ?? 9999;
  }
  gate();
  paintSheet();
}

function panel(title, ...kids) {
  const box = el("section", "panel");
  box.append(el("h2", "", title), ...kids);
  return box;
}

function emptyState() {
  const box = el("article", "card empty");
  box.innerHTML = FLAME;
  box.append(
    el("h3", "", "No skills yet"),
    el("p", "muted", "Add something you want to learn. Log 15 minutes and your streak starts."),
    needs(button("Add your first skill", "primary big", openAdd)),
  );
  return box;
}

const needs = (b) => { b.classList.add("needs"); return b; };

function streakHero() {
  const st = stats().streak || {};
  const current = num(st.current);
  const box = el("article", "card hero" + (current ? "" : " cold"));
  box.innerHTML = FLAME;
  const text = el("div", "herotext");
  const count = el("div", "count");
  count.append(el("b", "", current), el("span", "", "day streak"));
  const chips = el("div", "row start");
  const done = !!st.today_done && fresh();
  chips.append(
    el("span", "chip " + (done ? "finished" : ""), !fresh() ? `as of ${day(iso(new Date(dataAt)))}` : done ? "Today ✓" : "Today: not yet"),
    el("span", "chip", `Best ${num(st.best)}`),
  );
  text.append(count, chips);
  box.append(text);
  return box;
}

function totals() {
  const s = stats();
  const row = el("div", "totals");
  for (const [label, value] of [["This week", s.week], ["This month", s.month], ["All time", s.total]]) {
    const t = el("div", "tile");
    t.append(el("b", "", mins(value)), el("span", "muted", label));
    row.append(t);
  }
  return row;
}

const level = (m) => (m <= 0 ? 0 : m < 15 ? 1 : m < 30 ? 2 : m < 60 ? 3 : 4);

function heatmap() {
  const days = list(stats().heatmap);
  const CELL = 15, STEP = 18, TOP = 18;
  const first = parse(days[0]?.date) || new Date();
  const offset = (first.getDay() + 6) % 7;   // Monday on top
  const weeks = Math.max(1, Math.ceil((offset + days.length) / 7));
  const root = svg("svg", { width: weeks * STEP + 12, height: TOP + 7 * STEP, class: "heat", role: "img", "aria-label": "Minutes learned per day, last 26 weeks" });
  const caption = el("p", "small-text muted heatcap", "Tap a day to see its minutes.");
  const describe = (d) => { caption.textContent = `${day(d.date)} · ${num(d.minutes) ? mins(d.minutes) : "nothing logged"}`; };
  let month = -1, labelAt = -9;
  days.forEach((d, i) => {
    const col = Math.floor((offset + i) / 7), row = (offset + i) % 7;
    const date = parse(d.date);
    if (date && date.getMonth() !== month) {
      // the month that begins the data gets no label when the next one is about to start
      if (col - labelAt >= 3 && !(i === 0 && date.getDate() > 14)) {
        root.append(svg("text", { x: col * STEP + 1, y: 11 }, date.toLocaleDateString("en-GB", { month: "short" })));
        labelAt = col;
      }
      month = date.getMonth();
    }
    const cell = svg("rect", { x: col * STEP + 1, y: TOP + row * STEP, width: CELL, height: CELL, rx: 3, class: `l${level(num(d.minutes))}` });
    if (i === days.length - 1 && fresh()) cell.classList.add("now");
    if (d.date === picked) { cell.classList.add("picked"); describe(d); }
    cell.addEventListener("click", () => {
      picked = d.date;
      root.querySelector(".picked")?.classList.remove("picked");
      cell.classList.add("picked");
      describe(d);
    });
    root.append(cell);
  });
  const scroller = el("div", "heatscroll");
  scroller.append(root);
  const legend = el("div", "legend");
  legend.append(el("span", "muted", "Less"));
  for (let i = 0; i < 5; i++) legend.append(el("i", `l${i}`));
  legend.append(el("span", "muted", "More"));
  return [scroller, caption, legend];
}

function bars() {
  const days = list(stats().last14);
  const W = 322, H = 126, BASE = 106, STEP = W / Math.max(14, days.length);
  const max = Math.max(30, ...days.map((d) => num(d.minutes)));
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "bars", role: "img", "aria-label": "Minutes per day, last 14 days" });
  root.append(svg("line", { x1: 0, x2: W, y1: BASE + 1, y2: BASE + 1, class: "axis" }));
  days.forEach((d, i) => {
    const m = num(d.minutes), h = m ? Math.max(5, (m / max) * 86) : 3;
    const isToday = d.date === today();
    const x = i * STEP + 3, w = STEP - 6;
    const bar = svg("rect", { x, y: BASE - h, width: w, height: h, rx: 3, class: isToday ? "bar now" : m ? "bar" : "bar none" });
    bar.append(svg("title", {}, `${day(d.date)}: ${m} min`));
    root.append(bar);
    if (m) root.append(svg("text", { x: x + w / 2, y: BASE - h - 4, class: "val" }, m));
    const date = parse(d.date);
    if (date) root.append(svg("text", { x: x + w / 2, y: H - 4, class: isToday ? "day now" : "day" }, "SMTWTFS"[date.getDay()]));
  });
  return root;
}

function donut() {
  let parts = list(stats().by_skill_week).filter((p) => num(p.minutes) > 0).sort((a, b) => b.minutes - a.minutes);
  if (parts.length > 6) parts = [...parts.slice(0, 5), { name: "Other", minutes: parts.slice(5).reduce((n, p) => n + p.minutes, 0) }];
  if (!parts.length) return el("p", "muted", "Nothing logged this week yet.");
  const total = parts.reduce((n, p) => n + p.minutes, 0);
  const box = el("div", "donutrow");
  const root = svg("svg", { viewBox: "0 0 120 120", class: "donut", role: "img", "aria-label": `${mins(total)} this week` });
  let at = 0;
  parts.forEach((p, i) => {
    const share = (p.minutes / total) * 100, gap = parts.length > 1 ? 0.8 : 0;
    root.append(svg("circle", {
      cx: 60, cy: 60, r: 46, fill: "none", stroke: WHEEL[i], "stroke-width": 20, pathLength: 100,
      "stroke-dasharray": `${Math.max(0.5, share - gap)} 100`, "stroke-dashoffset": -at, transform: "rotate(-90 60 60)",
    }));
    at += share;
  });
  root.append(svg("text", { x: 60, y: 60, class: "big" }, total < 60 ? total : `${Math.round(total / 6) / 10}h`));
  root.append(svg("text", { x: 60, y: 76, class: "sub" }, total < 60 ? "min" : "week"));
  const legend = el("ul", "keys");
  parts.forEach((p, i) => {
    const li = el("li");
    const dot = el("i");
    dot.style.background = WHEEL[i];
    li.append(dot, el("span", "", p.name), el("b", "", mins(p.minutes)));
    legend.append(li);
  });
  box.append(root, legend);
  return box;
}

function ring(pct) {
  const p = Math.min(100, num(pct));
  const root = svg("svg", { viewBox: "0 0 44 44", class: "ring", role: "img", "aria-label": `${p}% of milestones done` });
  root.append(
    svg("circle", { cx: 22, cy: 22, r: 18, class: "track" }),
    svg("circle", { cx: 22, cy: 22, r: 18, class: "fill", pathLength: 100, "stroke-dasharray": `${p} 100`, transform: "rotate(-90 22 22)", visibility: p ? "visible" : "hidden" }),
    svg("text", { x: 22, y: 26 }, `${Math.round(p)}%`),
  );
  return root;
}

async function logTime(btn, s, minutes, extra = {}) {
  if (!up()) return false;
  N.vibrate(15);
  btn.classList.remove("thwip");
  void btn.offsetWidth;   // restart the burst
  btn.classList.add("thwip");
  return change(btn, "skill_log", { id: s.id, minutes, ...extra }, `Thwip! +${minutes} min`);
}

function skillCard(s, stale) {
  const box = el("article", `card skill ${STATUS[s.status] ? s.status : ""}`);
  const info = button("", "skillhead", () => openSheet(s.id));
  info.setAttribute("aria-label", `Details of ${s.name}`);
  const words = el("span", "words");
  const title = el("span", "row start");
  title.append(el("strong", "", s.name), el("span", `chip s-${s.status}`, STATUS[s.status] || s.status));
  words.append(title, el("span", "label" + (late(s, stale) ? " late" : ""), s.label || ""));
  info.append(words, ring(s.progress));
  box.append(info);

  const facts = el("div", "facts muted");
  facts.append(el("span", "", `${mins(s.minutes?.total)} total`), el("span", "", `${mins(s.minutes?.week)} this week`));
  if (num(s.streak)) facts.append(el("span", "warn", `🔥 ${num(s.streak)} day${s.streak === 1 ? "" : "s"}`));
  box.append(facts);
  if (s.next_milestone) box.append(el("p", "next", `Next: ${s.next_milestone}`));
  if (s.status === "done") return box;

  const row = el("div", "logrow");
  for (const m of [15, 30]) {
    const b = needs(button(`+${m} min`, "primary", () => logTime(b, s, m)));
    row.append(b);
  }
  row.append(needs(button(custom === s.id ? "Close" : "Custom", "", () => {
    custom = custom === s.id ? null : s.id;
    render();
  })));
  box.append(row);
  if (custom === s.id) box.append(customForm(s));
  return box;
}

function field(label, attrs) {
  const wrap = el("label", "field");
  wrap.append(el("span", "muted", label));
  const input = el(attrs.tag || "input");
  for (const [k, v] of Object.entries(attrs)) if (k !== "tag") input[k] = v;
  wrap.append(input);
  return [wrap, input];
}

function form(submitLabel, fields, onSubmit) {
  const f = el("form", "stack");
  const b = needs(button(submitLabel, "primary", () => {}));
  b.type = "submit";
  f.append(...fields, b);
  f.addEventListener("submit", (e) => { e.preventDefault(); if (up()) onSubmit(b); });
  return f;
}

function customForm(s) {
  const [a, minutes] = field("Minutes", { type: "number", min: 1, max: 600, required: true, inputMode: "numeric" });
  const [b, date] = field("Day", { type: "date", value: today(), min: daysAgo(7), max: today(), required: true });
  const [c, note] = field("Note (optional)", { type: "text", maxLength: 120 });
  const two_ = el("div", "cols");
  two_.append(a, b);
  const f = form("Log it", [two_, c], async (btn) => {
    const extra = { date: date.value };
    if (note.value.trim()) extra.note = note.value.trim();
    document.activeElement?.blur();
    custom = null;
    if (!(await logTime(btn, s, Math.round(Number(minutes.value)), extra))) { custom = s.id; }
  });
  return f;
}

// ---- home card -------------------------------------------------------------------------

function paintHome() {
  const card = $("learnhome");
  card.hidden = !data || !has("skill_list");
  if (card.hidden) return;
  const st = stats().streak || {};
  const all = skills();
  const top = all.find((s) => s.status === "learning") || all.find((s) => s.status !== "done");
  const stale = list(stats().stale).length;
  const head = el("span", "row");
  head.append(el("span", "title", "Learning"), el("span", "chip" + (st.today_done && fresh() ? " finished" : ""), `🔥 ${num(st.current)} day${st.current === 1 ? "" : "s"}`));
  const line = top ? `${top.name} · ${top.label || STATUS[top.status] || ""}` : all.length ? "Everything done. Add the next one." : "Add your first skill";
  card.replaceChildren(head, el("span", "muted", line));
  if (stale) card.append(el("span", "late", `${stale} planned skill${stale === 1 ? "" : "s"} waiting to start`));
}

// ---- sheet -----------------------------------------------------------------------------

function openSheet(id) { sheet = { id }; sheetSig = ""; paintSheet(); $("sheetbody").scrollTop = 0; }
function openAdd() { sheet = { add: true }; sheetSig = ""; paintSheet(); $("sheetbody").scrollTop = 0; }

/** true if there was a sheet to close. */
function closeSheet() {
  if (!sheet) return false;
  sheet = null;
  $("sheet").hidden = true;
  $("sheetbody").replaceChildren();
  return true;
}

function paintSheet() {
  if (!sheet) return;
  let kids;
  if (sheet.add) {
    if (sheetSig === "add") return;
    sheetSig = "add";
    $("sheettitle").textContent = "Add skill";
    kids = [addForm()];
  } else {
    const s = skills().find((x) => x.id === sheet.id);
    if (!s) { closeSheet(); return; }
    const sig = JSON.stringify(s);
    if (sig === sheetSig) return;
    sheetSig = sig;
    $("sheettitle").textContent = s.name;
    kids = details(s);
  }
  const body = $("sheetbody"), top = body.scrollTop;
  const openEdit = !!body.querySelector("details")?.open;
  body.replaceChildren(...kids);
  if (openEdit && body.querySelector("details")) body.querySelector("details").open = true;
  body.scrollTop = top;
  $("sheet").hidden = false;
  gate();
}

function skillFields(s = {}) {
  const [a, name] = field("Skill", { type: "text", maxLength: 60, required: true, value: s.name || "", placeholder: "Rust, Docker, guitar…" });
  const [b, why] = field("Why", { type: "text", maxLength: 200, value: s.why || "", placeholder: "What you want it for" });
  const [c, start] = field("Planned start", { type: "date", required: true, value: s.planned_start || today() });
  const [d, target] = field("Target (optional)", { type: "date", value: s.target || "" });
  const dates = el("div", "cols");
  dates.append(c, d);
  const values = () => ({ name: name.value.trim(), why: why.value.trim(), planned_start: start.value, target: target.value });
  return { nodes: [a, b, dates], values };
}

function addForm() {
  const { nodes, values } = skillFields();
  return form("Add skill", nodes, async (btn) => {
    const v = values();
    if (!v.name) return;
    if (!v.target) delete v.target;
    if (!v.why) delete v.why;
    if (await change(btn, "skill_add", v, "Skill added")) closeSheet();
  });
}

function details(s) {
  const out = [];
  const head = el("div", "row");
  const words = el("div", "words");
  words.append(el("div", "label" + (late(s, staleIds()) ? " late" : ""), s.label || ""));
  if (s.why) words.append(el("div", "muted", s.why));
  words.append(el("div", "muted small-text", [`Planned start ${day(s.planned_start)}`, s.target ? `target ${day(s.target)}` : ""].filter(Boolean).join(" · ")));
  head.append(words, ring(s.progress));
  out.push(head);

  const states = el("div", "segments");
  for (const [key, label] of Object.entries(STATUS)) {
    const b = needs(button(label, key === s.status ? "primary" : "", () => {
      if (key !== s.status) change(b, "skill_update", { id: s.id, status: key }, `Status: ${label}`);
    }));
    b.setAttribute("aria-pressed", String(key === s.status));
    states.append(b);
  }
  out.push(states);
  if (fresh() && num(s.minutes?.today)) {
    const undo = needs(button(`Undo today's ${mins(s.minutes.today)}`, "small", () => {
      if (confirm(`Remove today's time for ${s.name}?`)) change(undo, "skill_unlog", { id: s.id, date: today() }, "Removed");
    }));
    out.push(undo);
  }

  out.push(el("h3", "", "Milestones"));
  const steps = list(s.milestones);
  if (steps.length) {
    const ul = el("ul", "checks");
    for (const m of steps) {
      const li = el("li");
      const label = el("label", m.done ? "done" : "");
      const box = el("input", "needs");
      box.type = "checkbox";
      box.checked = !!m.done;
      box.addEventListener("change", async () => {
        N.vibrate(15);
        const want = box.checked;
        if (!(await change(box, "skill_milestone", { id: s.id, milestone_id: m.id, done: want }))) box.checked = !want;
      });
      label.append(box, el("span", "", m.title));
      li.append(label);
      ul.append(li);
    }
    out.push(ul);
  } else out.push(el("p", "muted", "No plan yet. Amrit can write 5–8 steps."));
  const plan = needs(button(steps.length ? "Redo the plan" : "Make a plan", steps.length ? "small" : "primary big", async () => {
    if (steps.length && !confirm("Replace these milestones with a new plan?")) return;
    plan.textContent = "Writing the plan…";
    const ok = await change(plan, "skill_plan", steps.length ? { id: s.id, replace: true } : { id: s.id }, "Plan ready", 180000);
    if (!ok) plan.textContent = steps.length ? "Redo the plan" : "Make a plan";
  }));
  out.push(plan);

  out.push(el("h3", "", "Resources"));
  const links = el("ul", "links");
  for (const r of list(s.resources)) {
    const li = el("li");
    const url = String(r.url || "");
    let node;
    if (/^https?:\/\//i.test(url)) { node = el("a", "", r.title || url); node.href = url; }
    else node = el("span", "", r.title || url);
    const remove = needs(button("✕", "small danger", () => {
      if (confirm(`Remove “${r.title || url}”?`)) change(remove, "skill_resource", { id: s.id, remove_url: url }, "Removed");
    }));
    remove.setAttribute("aria-label", `Remove ${r.title || url}`);
    li.append(node, remove);
    links.append(li);
  }
  if (!links.children.length) links.append(el("li", "muted", "No links yet."));
  out.push(links);
  const [ta, title] = field("Title", { type: "text", maxLength: 120, required: true });
  const [ua, url] = field("Link", { type: "url", required: true, placeholder: "https://…", pattern: "https?://.+" });
  out.push(form("Add link", [ta, ua], async (btn) => {
    if (await change(btn, "skill_resource", { id: s.id, title: title.value.trim(), url: url.value.trim() }, "Link added")) {
      title.value = url.value = "";
    }
  }));

  const edit = el("details");
  edit.append(el("summary", "", "Edit skill"));
  const { nodes, values } = skillFields(s);
  edit.append(form("Save changes", nodes, async (btn) => {
    const v = values();
    if (!v.name) return;
    if (!v.target && !s.target) delete v.target;   // "" only when an old target is being cleared
    document.activeElement?.blur();
    await change(btn, "skill_update", { id: s.id, ...v }, "Saved");
  }));
  out.push(edit);

  const del = needs(button("Delete skill", "danger big", async () => {
    if (!confirm(`Delete “${s.name}” and all its logged time? This cannot be undone.`)) return;
    if (await change(del, "skill_delete", { id: s.id }, "Deleted")) closeSheet();
  }));
  out.push(del);
  return out;
}

// ---- wiring ----------------------------------------------------------------------------

$("skilladd").onclick = openAdd;
$("sheetclose").onclick = closeSheet;
$("sheet").addEventListener("click", (e) => { if (e.target === $("sheet")) closeSheet(); });
$("learnhome").onclick = open;

return { refresh, restore, render, reset, closeSheet };
};
