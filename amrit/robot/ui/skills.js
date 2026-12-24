"use strict";
// Skills: what you want to learn, the time you put in, and the streak. Contract:
// docs/SKILLS.md. Names, notes, milestones and links come from the daemon and are untrusted:
// everything goes on the page with textContent (through el() and sv()). Charts are
// hand-made SVG.

let skills = { list: [], stats: null }, skSig = "", skOpen = null, skConfirm = null, skSeq = 0;
const skPlanning = new Set();
const SK_STATUS = ["planned", "learning", "paused", "done"];
const SK_ORDER = { learning: 0, planned: 1, paused: 2, done: 3 };
// donut slices: validated against the dark surface (dataviz validate_palette.js)
const SK_HUES = ["#e34561", "#2b9fc9", "#c98500", "#7d70e0", "#1f9e70"];
const SK_OTHER = "#5b6b7c";

function sv(tag, attrs = {}, ...kids) {
  const n = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "text") n.textContent = v;
    else n.setAttribute(k, v);
  }
  for (const k of kids.flat()) if (k != null && k !== false) n.append(k);
  return n;
}
const isoDay = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const dayOf = (iso) => new Date(iso + "T00:00:00");
const dayLabel = (iso) => dayOf(iso).toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" });
function fmtMin(m) {
  m = m || 0;
  if (m < 60) return m + " min";
  return Math.floor(m / 60) + "h" + (m % 60 ? " " + (m % 60) + "m" : "");
}
const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;

// ---- loading ---------------------------------------------------------------------------
async function loadSkills(poll) {
  if (!bridge) return;
  const box = $("#skillsBody");
  if (!skills.stats && !box.children.length) box.append(el("div", { class: "skeleton" }), el("div", { class: "skeleton" }), el("div", { class: "skeleton" }));
  const seq = ++skSeq;
  const res = await once("skill_list", {});
  if (seq !== skSeq) return;                       // a newer request is on its way
  if (res.type !== "skills") {
    if (!skills.stats) box.replaceChildren(el("div", { class: "empty" },
      el("p", { text: res.message || "Skills are not available." }),
      el("button", { class: "btn no", text: "Try again", onclick: () => loadSkills() })));
    else skSay(res.message || "Could not refresh.");
    return;
  }
  const sig = JSON.stringify([res.skills, res.stats]);
  if (poll && sig === skSig) return;
  // a background refresh never pulls a half-typed field out from under you
  if (poll && skTyping()) return;
  skSig = sig;
  skills = { list: res.skills || [], stats: res.stats };
  renderSkills();
}
function skTyping() {
  return $$("#skillsBody input, #skDrawer input, #skDrawer textarea, #skDrawer select").some((i) =>
    i === document.activeElement || (i.tagName === "SELECT" ? ![...i.options].some((o) => o.selected && o.defaultSelected) : i.type !== "checkbox" && i.value !== i.defaultValue));
}
function skSay(text) {
  const t = $("#skToast");
  t.textContent = text;
  t.hidden = false;
  clearTimeout(skSay.timer);
  skSay.timer = setTimeout(() => { t.hidden = true; }, 5000);
}
/* one change, then a fresh list */
async function skDo(method, params, button) {
  if (button) button.disabled = true;
  const res = await once(method, params);
  if (button) button.disabled = false;
  if (res.type === "error") { skSay(res.message || "That didn't work."); return false; }
  skSig = "";
  await loadSkills();
  return true;
}

// ---- tooltip ---------------------------------------------------------------------------
function tip(node, text) {
  node.addEventListener("pointermove", (e) => {
    const t = $("#skTip");
    t.textContent = text;
    t.hidden = false;
    const w = t.offsetWidth;
    t.style.left = Math.max(8, Math.min(innerWidth - w - 8, e.clientX - w / 2)) + "px";
    t.style.top = (e.clientY - t.offsetHeight - 12) + "px";
  });
  node.addEventListener("pointerleave", () => { $("#skTip").hidden = true; });
  return node;
}

// ---- streak hero -----------------------------------------------------------------------
function flame(alive, done) {
  return sv("svg", { viewBox: "0 0 100 120", class: "sk-flame" + (alive ? "" : " cold") + (alive && !done ? " waiting" : ""), "aria-hidden": "true" },
    sv("path", { class: "f1", d: "M50 4C54 26 84 40 86 70C88 98 71 116 50 116C29 116 12 99 14 74C15 58 25 49 30 38C33 48 37 54 43 56C38 36 43 18 50 4Z" }),
    sv("path", { class: "f2", d: "M52 46C56 62 72 70 72 89C72 103 62 113 50 113C38 113 28 103 29 89C30 79 36 73 40 67C42 74 45 77 49 78C46 66 48 55 52 46Z" }),
    sv("path", { class: "f3", d: "M50 77C53 86 62 90 62 99C62 107 57 112 50 112C43 112 38 107 38 99C39 92 47 87 50 77Z" }));
}
function heroNode(st) {
  const s = st.streak || { current: 0, best: 0, today_done: false };
  const word = s.today_done ? "Today \u2713" : "Today: not yet";
  const line = s.today_done ? `${fmtMin(st.today)} in today. Streak is safe.`
    : s.current ? "Log some time before midnight to keep it." : "Log any time today to start a streak.";
  const stale = (st.stale || [])[0];
  return el("section", { class: "hud sk-hero" },
    el("h2", { text: "Streak" }),
    el("div", { class: "sk-hero-row" },
      flame(s.current > 0, s.today_done),
      el("div", {},
        el("div", { class: "sk-big" }, el("span", { text: s.current }), el("small", { text: s.current === 1 ? "day" : "days" })),
        el("div", { class: "note", text: "Best " + plural(s.best, "day") }),
        el("div", { class: "sk-today" + (s.today_done ? " done" : ""), text: word }))),
    el("p", { class: "note sk-line", text: line }),
    stale ? el("p", { class: "note sk-stale", text: `You planned to start ${stale.name} ${plural(stale.since_planned, "day")} ago.` }) : null);
}

// ---- last 14 days ----------------------------------------------------------------------
function barsNode(st) {
  const data = st.last14 || [];
  const W = 560, H = 150, base = 128, top = 18, left = 6;
  const max = Math.max(30, ...data.map((d) => d.minutes));
  const step = (W - left - 52) / Math.max(1, data.length), bw = Math.min(24, step - 8);
  const today = isoDay(new Date());
  const svg = sv("svg", { viewBox: `0 0 ${W} ${H}`, class: "sk-bars", role: "img", "aria-label": "Minutes per day, last 14 days" });
  for (const f of [1, 0.5]) {
    const y = base - (base - top) * f;
    svg.append(sv("line", { x1: 0, x2: W, y1: y, y2: y, class: "grid" }),
      sv("text", { x: W, y: y - 4, "text-anchor": "end", class: "axis", text: Math.round(max * f) + " min" }));
  }
  svg.append(sv("line", { x1: 0, x2: W, y1: base, y2: base, class: "base" }));
  data.forEach((d, i) => {
    const x = left + i * step + (step - bw) / 2, h = d.minutes ? Math.max(3, (base - top) * d.minutes / max) : 0;
    const now = d.date === today, r = Math.min(4, h);
    const g = sv("g", { class: "col" + (now ? " now" : "") },
      sv("rect", { x: left + i * step, y: 0, width: step, height: H, class: "hit" }),
      h ? sv("path", { class: "bar", d: `M${x} ${base}v${-(h - r)}q0 ${-r} ${r} ${-r}h${bw - 2 * r}q${r} 0 ${r} ${r}v${h - r}z` })
        : sv("rect", { class: "none", x, y: base - 2, width: bw, height: 2 }),
      sv("text", { x: x + bw / 2, y: H - 6, "text-anchor": "middle", class: "axis", text: now ? "today" : dayOf(d.date).getDate() }),
      now && d.minutes ? sv("text", { x: x + bw / 2, y: base - h - 6, "text-anchor": "middle", class: "val", text: d.minutes }) : null);
    svg.append(tip(g, `${dayLabel(d.date)} \u00B7 ${fmtMin(d.minutes)}`));
  });
  const num = (label, v) => el("div", {}, el("b", { text: fmtMin(v) }), el("span", { text: label }));
  return el("section", { class: "hud" },
    el("h2", { text: "Last 14 days" }),
    el("div", { class: "sk-nums" }, num("this week", st.week), num("this month", st.month), num("all time", st.total)),
    svg);
}

// ---- heatmap ---------------------------------------------------------------------------
const level = (m) => (!m ? 0 : m < 15 ? 1 : m < 30 ? 2 : m < 60 ? 3 : 4);
function heatNode(st) {
  const data = st.heatmap || [];
  const lead = data.length ? (dayOf(data[0].date).getDay() + 6) % 7 : 0;   // Monday on top
  const weeks = Math.max(1, Math.ceil((data.length + lead) / 7));
  const C = 13, G = 3, L = 30, T = 18, W = L + weeks * (C + G), H = T + 7 * (C + G);
  const svg = sv("svg", { viewBox: `0 0 ${W} ${H}`, class: "sk-heat", role: "img",
    "aria-label": `Daily minutes over the last ${weeks} weeks: ${plural(data.filter((d) => d.minutes).length, "active day")}` });
  for (const [row, name] of [[0, "Mon"], [2, "Wed"], [4, "Fri"]]) svg.append(sv("text", { x: 0, y: T + row * (C + G) + 10, class: "axis", text: name }));
  let month = -1, lastLabel = -9;
  const today = isoDay(new Date());
  data.forEach((d, i) => {
    const col = Math.floor((i + lead) / 7), row = (i + lead) % 7, date = dayOf(d.date);
    if ((row === 0 || i === 0) && date.getMonth() !== month) {
      month = date.getMonth();
      // a month with only a sliver at the left edge gets no name, so names never collide
      const ahead = data[i + 14];
      if (col - lastLabel >= 3 && col <= weeks - 2 && (i > 0 || (ahead && dayOf(ahead.date).getMonth() === month))) {
        svg.append(sv("text", { x: L + col * (C + G), y: 10, class: "axis", text: date.toLocaleDateString(undefined, { month: "short" }) }));
        lastLabel = col;
      }
    }
    const cell = sv("rect", { x: L + col * (C + G), y: T + row * (C + G), width: C, height: C, rx: 3,
      class: "cell l" + level(d.minutes) + (d.date === today ? " now" : "") });
    svg.append(tip(cell, `${dayLabel(d.date)} \u00B7 ${d.minutes ? fmtMin(d.minutes) : "nothing logged"}`));
  });
  const legend = el("div", { class: "sk-legend", title: "0, under 15, 15 to 29, 30 to 59, 60 minutes or more" }, "Less",
    [0, 1, 2, 3, 4].map((n) => el("span", { class: "l" + n })), "More");
  return el("section", { class: "hud" }, el("h2", { text: `Last ${Math.round(data.length / 7)} weeks` }), svg, legend);
}

// ---- this week by skill ------------------------------------------------------------------
function donutNode(st) {
  const all = (st.by_skill_week || []).filter((s) => s.minutes > 0).sort((a, b) => b.minutes - a.minutes);
  const n = (id) => Number(String(id).replace(/\D/g, "")) || 0;
  // hues are handed out in id order, so a skill keeps its colour when the ranking changes
  const top = all.slice(0, SK_HUES.length).sort((a, b) => n(a.id) - n(b.id))
    .map((s, i) => ({ ...s, color: SK_HUES[i] }));
  const rest = all.slice(SK_HUES.length).reduce((t, s) => t + s.minutes, 0);
  if (rest) top.push({ name: "Other", minutes: rest, color: SK_OTHER });
  top.sort((a, b) => (a.name === "Other") - (b.name === "Other") || b.minutes - a.minutes);
  const total = top.reduce((t, s) => t + s.minutes, 0);
  const box = el("section", { class: "hud" }, el("h2", { text: "This week by skill" }));
  if (!total) { box.append(el("p", { class: "note", text: "Nothing logged this week yet." })); return box; }
  const R = 46, len = 2 * Math.PI * R, gap = top.length > 1 ? 2.5 : 0;
  const svg = sv("svg", { viewBox: "0 0 120 120", class: "sk-donut", role: "img", "aria-label": `${fmtMin(total)} this week` });
  let at = 0;
  for (const s of top) {
    const part = len * s.minutes / total;
    const c = sv("circle", { cx: 60, cy: 60, r: R, fill: "none", stroke: s.color, "stroke-width": 16,
      "stroke-dasharray": `${Math.max(1, part - gap)} ${len}`, "stroke-dashoffset": -at, transform: "rotate(-90 60 60)" });
    svg.append(tip(c, `${s.name} \u00B7 ${fmtMin(s.minutes)} \u00B7 ${Math.round(100 * s.minutes / total)}%`));
    at += part;
  }
  svg.append(sv("text", { x: 60, y: 61, "text-anchor": "middle", class: "mid", text: fmtMin(total) }),
    sv("text", { x: 60, y: 75, "text-anchor": "middle", class: "axis", text: "this week" }));
  const legend = el("ul", { class: "sk-keys" }, top.map((s) => {
    const dot = el("i");
    dot.style.background = s.color;
    return el("li", {}, dot, el("span", { text: s.name }), el("b", { text: fmtMin(s.minutes) }));
  }));
  box.append(el("div", { class: "sk-donut-row" }, svg, legend));
  return box;
}

// ---- cards -----------------------------------------------------------------------------
function ring(pct, label) {
  const R = 19, len = 2 * Math.PI * R;
  return sv("svg", { viewBox: "0 0 48 48", class: "sk-ring", role: "img", "aria-label": label },
    sv("circle", { cx: 24, cy: 24, r: R, class: "bg" }),
    pct > 0 ? sv("circle", { cx: 24, cy: 24, r: R, class: "fg", "stroke-dasharray": `${len * pct / 100} ${len}`, transform: "rotate(-90 24 24)" }) : null,
    sv("text", { x: 24, y: 28, "text-anchor": "middle", text: pct + "%" }));
}
function isLate(s) {
  const d = s.days || {};
  return (d.to_target != null && d.to_target < 0) || (skills.stats.stale || []).some((x) => x.id === s.id);
}
function logButton(s, minutes) {
  const b = el("button", { class: "btn no", text: `+${minutes} min`, "aria-label": `Log ${minutes} minutes on ${s.name}`, dataset: { key: `${s.id}:${minutes}` } });
  b.addEventListener("click", () => skDo("skill_log", { id: s.id, minutes }, b));
  return b;
}
function cardFor(s) {
  const mins = s.minutes || { total: 0, week: 0, today: 0 };
  const custom = el("input", { class: "inl", type: "number", min: "1", max: "600", placeholder: "min", "aria-label": `Custom minutes for ${s.name}` });
  const add = el("button", { class: "btn no", type: "submit", text: "Log", dataset: { key: `${s.id}:log` } });
  const form = el("form", { class: "sk-log", onsubmit: async (e) => {
    e.preventDefault();
    const m = Number(custom.value);
    if (!Number.isInteger(m) || m < 1 || m > 600) { skSay("Minutes: a whole number from 1 to 600."); custom.focus(); return; }
    custom.value = "";
    custom.blur();
    skDo("skill_log", { id: s.id, minutes: m }, add);
  } }, logButton(s, 15), logButton(s, 30), custom, add);
  const open = el("button", { class: "sk-name", text: s.name, "aria-haspopup": "dialog", dataset: { key: `${s.id}:open` } });
  const card = el("article", { class: "hud sk-card " + s.status + (isLate(s) ? " late" : ""), onclick: (e) => {
    if (!e.target.closest(".sk-log, a")) openSkill(s.id);
  } },
    el("div", { class: "sk-card-top" },
      el("div", { class: "sk-title" }, open, el("span", { class: "sk-chip " + s.status, text: s.status })),
      ring(s.progress || 0, `${s.progress || 0}% of milestones done`)),
    el("p", { class: "sk-label", text: s.label || "" }),
    el("div", { class: "sk-meta" },
      el("span", {}, el("b", { text: fmtMin(mins.total) }), " total"),
      el("span", {}, el("b", { text: fmtMin(mins.week) }), " this week"),
      el("span", { class: s.streak ? "hot" : "" }, el("b", { text: plural(s.streak || 0, "day") }), " streak")),
    el("p", { class: "sk-next" }, s.next_milestone ? ["Next: ", el("span", { text: s.next_milestone })]
      : (s.milestones || []).length ? "All milestones done" : "No plan yet. Open to make one."),
    s.status === "done" ? null : form);
  return card;
}

function renderSkills() {
  const box = $("#skillsBody"), st = skills.stats;
  if (!st) return;
  const key = document.activeElement?.dataset?.key;
  $("#skTip").hidden = true;
  if (!skills.list.length) {
    box.replaceChildren(el("div", { class: "sk-empty" }, flame(false, false),
      el("h2", { text: "What do you want to learn?" }),
      el("p", { class: "note", text: "Add your first skill. Log a few minutes a day and watch the streak grow." }),
      el("button", { class: "btn yes", onclick: () => toggleAdd(true) }, icon(0xE710), "Add your first skill")));
  } else {
    const list = [...skills.list].sort((a, b) => (SK_ORDER[a.status] ?? 9) - (SK_ORDER[b.status] ?? 9));
    const c = st.counts || {};
    box.replaceChildren(
      el("div", { class: "sk-row one" }, heroNode(st), barsNode(st)),
      el("div", { class: "sk-row two" }, heatNode(st), donutNode(st)),
      el("h3", { class: "sk-h", text: "Your skills" },
        el("span", { text: SK_STATUS.filter((k) => c[k]).map((k) => `${c[k]} ${k}`).join(" \u00B7 ") })),
      el("div", { class: "sk-cards" }, list.map(cardFor)));
  }
  renderDrawer();
  if (key) $$("[data-key]").find((n) => n.dataset.key === key)?.focus({ preventScroll: true });
}

// ---- details drawer ----------------------------------------------------------------------
function openSkill(id) {
  skOpen = id; skConfirm = null;
  renderDrawer();
  $("#skClose")?.focus();
}
function closeSkill() {
  const id = skOpen;
  skOpen = null; skConfirm = null;
  renderDrawer();
  $$("[data-key]").find((n) => n.dataset.key === id + ":open")?.focus({ preventScroll: true });
}
function skField(label, input) { return el("label", { class: "field" }, label, input); }
function section(title, ...kids) { return el("section", { class: "sk-sec" }, el("h3", { text: title }), ...kids); }

function renderDrawer() {
  const drawer = $("#skDrawer");
  const s = skills.list.find((x) => x.id === skOpen);
  $("#skShade").hidden = !s;
  drawer.hidden = !s;
  if (!s) { skOpen = null; drawer.replaceChildren(); delete drawer.dataset.id; return; }
  const scrolled = drawer.dataset.id === s.id ? drawer.scrollTop : 0;
  drawer.dataset.id = s.id;
  drawer.setAttribute("aria-label", s.name);

  // milestones
  const ms = s.milestones || [];
  const checks = el("ul", { class: "sk-checks" }, ms.map((m) => {
    const box = el("input", { type: "checkbox", checked: !!m.done, dataset: { key: `${s.id}:${m.id}` } });
    box.addEventListener("change", () => skDo("skill_milestone", { id: s.id, milestone_id: m.id, done: box.checked }, box));
    return el("li", {}, el("label", { class: m.done ? "done" : "" }, box, el("span", { text: m.title })));
  }));
  const busy = skPlanning.has(s.id);
  const redo = skConfirm === "plan";
  const plan = el("button", { class: "btn " + (ms.length ? "no" : "yes"), disabled: busy, dataset: { key: `${s.id}:plan` },
    text: busy ? "Planning\u2026" : !ms.length ? "Make a plan" : redo ? "Yes, replace these milestones" : "Make a new plan" });
  plan.addEventListener("click", async () => {
    if (ms.length && !redo) { skConfirm = "plan"; renderDrawer(); return; }
    skConfirm = null;
    skPlanning.add(s.id);
    renderDrawer();
    const res = await once("skill_plan", ms.length ? { id: s.id, replace: true } : { id: s.id });
    skPlanning.delete(s.id);
    if (res.type === "error") { skSay(res.message || "Could not make a plan."); renderDrawer(); return; }
    skSig = "";
    loadSkills();
  });

  // log an earlier day, with a note; undo a day
  const back = new Date(); back.setDate(back.getDate() - 7);
  const today = isoDay(new Date());
  const lm = el("input", { type: "number", min: "1", max: "600", required: true, placeholder: "30" });
  const ld = el("input", { type: "date", value: today, min: isoDay(back), max: today, required: true });
  const ln = el("input", { type: "text", maxlength: "120", placeholder: "chapter 4" });
  const logBtn = el("button", { class: "btn yes", type: "submit", text: "Log time" });
  const undo = el("button", { class: "btn no", type: "button", text: "Remove that day", title: "Removes all time logged for this skill on the chosen date" });
  undo.addEventListener("click", () => skDo("skill_unlog", { id: s.id, date: ld.value }, undo));
  const logForm = el("form", { onsubmit: async (e) => {
    e.preventDefault();
    const p = { id: s.id, minutes: Number(lm.value), date: ld.value };
    if (ln.value.trim()) p.note = ln.value.trim();
    if (await skDo("skill_log", p, logBtn)) { lm.value = ""; ln.value = ""; ld.value = today; }
  } },
    el("div", { class: "sk-grid3" }, skField("Minutes", lm), skField("Day", ld), skField("Note", ln)),
    el("div", { class: "actions" }, logBtn, undo));

  // resources
  const res = el("ul", { class: "sk-res" }, (s.resources || []).map((r) => {
    const rm = el("button", { class: "icon-btn danger", type: "button", "aria-label": `Remove ${r.title}`, title: "Remove" }, icon(0xE711));
    rm.addEventListener("click", () => skDo("skill_resource", { id: s.id, remove_url: r.url }, rm));
    const link = /^https?:\/\//i.test(r.url) ? el("a", { href: "#", dataset: { url: r.url }, title: r.url, text: r.title }) : el("span", { text: r.title });
    return el("li", {}, link, rm);
  }));
  const rt = el("input", { class: "inl", type: "text", maxlength: "120", placeholder: "Title", "aria-label": "Resource title", required: true });
  const ru = el("input", { class: "inl", type: "url", maxlength: "500", placeholder: "https://\u2026", "aria-label": "Resource link", required: true });
  const rb = el("button", { class: "btn no", type: "submit", text: "Add" });
  const resForm = el("form", { class: "sk-resform", onsubmit: async (e) => {
    e.preventDefault();
    if (!/^https?:\/\//i.test(ru.value.trim())) { skSay("Links start with http:// or https://"); return; }
    if (await skDo("skill_resource", { id: s.id, title: rt.value.trim(), url: ru.value.trim() }, rb)) { rt.value = ""; ru.value = ""; renderDrawer(); }
  } }, rt, ru, rb);

  // edit
  const en = el("input", { type: "text", maxlength: "80", value: s.name, required: true });
  const ew = el("textarea", { maxlength: "300", text: s.why || "" });
  const ep = el("input", { type: "date", value: s.planned_start || "" });
  const et = el("input", { type: "date", value: s.target || "" });
  const es = el("select", {}, SK_STATUS.map((k) => el("option", { value: k, selected: k === s.status, text: k })));
  const save = el("button", { class: "btn yes", type: "submit", text: "Save changes" });
  const editForm = el("form", { onsubmit: async (e) => {
    e.preventDefault();
    const p = { id: s.id, name: en.value.trim(), why: ew.value.trim(), target: et.value || null };
    if (!p.name) { skSay("A skill needs a name."); return; }
    if (ep.value) p.planned_start = ep.value;
    if (es.value !== s.status) p.status = es.value;
    for (const i of [en, ew, ep, et]) i.defaultValue = i.value;
    if (await skDo("skill_update", p, save)) { skSay("Saved."); renderDrawer(); }
  } },
    skField("Name", en), skField("Why", ew),
    el("div", { class: "sk-grid3" }, skField("Planned start", ep), skField("Target", et), skField("Status", es)),
    el("div", { class: "actions" }, save));

  // delete, asked twice
  let del;
  if (skConfirm === "delete") {
    const yes = el("button", { class: "btn no sk-danger", text: "Yes, delete" });
    yes.addEventListener("click", async () => { if (await skDo("skill_delete", { id: s.id }, yes)) closeSkill(); });
    del = el("div", { class: "vconfirm" }, el("span", { text: "Delete this skill and all its logged time?" }), yes,
      el("button", { class: "btn ghost", text: "Keep it", onclick: () => { skConfirm = null; renderDrawer(); } }));
  } else {
    del = el("button", { class: "btn ghost", dataset: { key: `${s.id}:del` }, onclick: () => { skConfirm = "delete"; renderDrawer(); drawer.scrollTop = drawer.scrollHeight; } },
      icon(0xE74D), "Delete skill");
  }

  const doneCount = ms.filter((m) => m.done).length;
  drawer.replaceChildren(
    el("div", { class: "sk-d-head" },
      el("div", {},
        el("h2", { text: s.name }),
        el("p", { class: "sk-label" + (isLate(s) ? " late" : ""), text: s.label || "" })),
      el("button", { class: "icon-btn", id: "skClose", "aria-label": "Close details", onclick: closeSkill }, icon(0xE711))),
    s.why ? el("p", { class: "note", text: s.why }) : "",
    section(ms.length ? `Milestones \u00B7 ${doneCount} of ${ms.length}` : "Milestones",
      ms.length ? checks : el("p", { class: "note", text: `${BOT} can write 5 to 8 steps for this skill.` }), plan),
    section("Log time", logForm),
    section("Resources", (s.resources || []).length ? res : el("p", { class: "note", text: "Books, courses, docs: keep the links here." }), resForm),
    section("Edit", editForm),
    el("div", { class: "sk-sec" }, del));
  drawer.scrollTop = scrolled;
}

// ---- add ---------------------------------------------------------------------------------
function toggleAdd(on) {
  const form = $("#skAdd");
  form.hidden = !on;
  if (!on) return;
  form.reset();
  $("#skAddStart").value = isoDay(new Date());
  $(".sk-scroll").scrollTop = 0;
  $("#skAddName").focus();
}
function wireSkills() {
  $("#skNew").addEventListener("click", () => toggleAdd($("#skAdd").hidden));
  $("#skAddCancel").addEventListener("click", () => toggleAdd(false));
  $("#skAdd").addEventListener("submit", async (e) => {
    e.preventDefault();
    const p = { name: $("#skAddName").value.trim() };
    if (!p.name) return;
    const why = $("#skAddWhy").value.trim(), start = $("#skAddStart").value, target = $("#skAddTarget").value;
    if (why) p.why = why;
    if (start) p.planned_start = start;
    if (target) p.target = target;
    if (await skDo("skill_add", p, $("#skAddGo"))) toggleAdd(false);
  });
  $("#skShade").addEventListener("click", closeSkill);
  addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || !$("#view-skills").classList.contains("on")) return;
    if (skOpen) closeSkill(); else toggleAdd(false);
  });
  // only while you can see it
  const fresh = () => { if (!document.hidden && $("#view-skills").classList.contains("on")) loadSkills(true); };
  setInterval(fresh, 60000);
  document.addEventListener("visibilitychange", fresh);
}
