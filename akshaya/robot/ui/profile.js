"use strict";
// Profile: who you are on one page. The tech stack fills itself from your git repos;
// skills, certificates, education, experience, links and resume you add once. Files
// (certificate PDFs, marksheets, the resume) live in the Vault and are linked by id.
// Everything you type goes on the page with textContent or input values, never as HTML.

let prof = null, profAuto = null, profVault = [], profEdit = false, draft = null;

const SECTIONS = {
  certificates: { title: "Certificates", fields: [["title", "Certificate"], ["issuer", "Issued by"], ["date", "Date"], ["url", "Link (https://)"]], file: "Certificates" },
  education: { title: "Education", fields: [["school", "School / college"], ["degree", "Course"], ["years", "Years"], ["score", "Score / CGPA"]], file: "Marksheets" },
  experience: { title: "Experience", fields: [["role", "Role"], ["org", "Where"], ["years", "When"], ["detail", "What you did"]] },
  links: { title: "Links", fields: [["label", "Name"], ["url", "https://…"]] },
};

async function loadProfile() {
  if (!bridge) return;
  const [p, v] = await Promise.all([once("profile_get", {}), once("vault_list", {})]);
  if (p.type !== "profile") { $("#profile").replaceChildren(problem({ error: p.message })); return; }
  prof = p.profile; profAuto = p.auto;
  applyBot(prof.bot_name);
  profVault = v.type === "vault" ? v.items : [];
  renderProfile();
}

function vaultName(id) {
  const f = profVault.find((x) => x.id === id);
  return f ? (f.title || f.name) : "";
}

function fileButton(id) {
  if (!id || !vaultName(id)) return null;
  return el("button", { class: "chip", title: vaultName(id), onclick: () => bridge.openVault(id) }, icon(0xE8A5), "Open file");
}

function vaultSelect(value, category, onchange, label = "File from your vault") {
  const sel = el("select", { class: "inl", onchange: (e) => onchange(e.target.value) },
    el("option", { value: "", text: "No file" }));
  const list = [...profVault].sort((a, b) => (b.category === category) - (a.category === category));
  for (const f of list) {
    const o = el("option", { value: f.id, text: `${f.title || f.name} · ${f.category}` });
    if (f.id === value) o.selected = true;
    sel.append(o);
  }
  return el("label", { class: "field" }, label, sel);
}

function input(obj, key, label, opts = {}) {
  const tag = opts.area ? "textarea" : "input";
  const n = el(tag, { placeholder: opts.ph || "", oninput: (e) => { obj[key] = e.target.value; } });
  n.value = obj[key] || "";
  return el("label", { class: "field" + (opts.wide ? " wide" : "") }, label, n);
}

function levelBar(skill, editable) {
  const bar = el("div", { class: "lvl" + (editable ? " edit" : ""), title: `level ${skill.level} of 5` });
  for (let i = 1; i <= 5; i++) {
    const seg = el("span", { class: i <= skill.level ? "on" : "" });
    if (editable) seg.addEventListener("click", () => { skill.level = i; renderProfile(); });
    bar.append(seg);
  }
  return bar;
}

function renderProfile() {
  const p = profEdit ? draft : prof;
  const box = $("#profile");
  const acts = $("#profileActions");
  if (profEdit) {
    acts.replaceChildren(
      el("button", { class: "btn no", text: "Cancel", onclick: () => { profEdit = false; renderProfile(); } }),
      el("button", { class: "btn yes", text: "Save profile", onclick: saveProfile }));
  } else {
    acts.replaceChildren(el("button", { class: "btn yes", onclick: startEdit }, icon(0xE70F), "Edit profile"));
  }

  // identity card
  const initials = (p.name || "You").split(/\s+/).map((w) => w[0]).join("").slice(0, 2).toUpperCase();
  const card = el("div", { class: "hud id-card" }, el("div", { class: "hex", text: initials }));
  if (profEdit) {
    card.append(el("div", { class: "form-grid", style: "grid-column:2" },
      input(p, "name", "Name"), input(p, "headline", "Headline", { ph: "CS student · Python and AI" }), input(p, "location", "Location"),
      input(p, "bot_name", "Your bot's name", { ph: "Akshaya" })));
  } else {
    card.append(
      el("div", { class: "id-name", text: p.name || "Add your name" }),
      el("div", { class: "id-head", text: p.headline || "Press Edit profile to fill this in." }),
      el("div", { class: "id-meta" }, el("span", { text: `Your bot: ${BOT}` })),
      el("div", { class: "id-meta" }, p.location ? el("span", { text: p.location }) : null,
        ...p.links.filter((l) => l.url).map((l) => el("a", { class: "linkchip", dataset: { url: l.url }, text: l.label || l.url })),
        p.resume_vault_id && vaultName(p.resume_vault_id)
          ? el("button", { class: "chip", onclick: () => bridge.openVault(p.resume_vault_id) }, icon(0xE8A5), "Resume") : null));
  }

  const grid = el("div", { class: "prof-grid" });

  // tech stack: detected + yours
  const st = el("div", { class: "hud wide" }, el("h2", { text: "Tech stack" }));
  const chips = el("div", { class: "stack" });
  for (const s of profAuto.stack) chips.append(el("span", { class: "tech", title: `used in ${s.repos} repo${s.repos === 1 ? "" : "s"}` }, s.name, el("small", { text: `×${s.repos}` })));
  p.stack.forEach((s, i) => chips.append(el("span", { class: "tech mine" }, s.name,
    profEdit ? el("button", { "aria-label": "Remove " + s.name, text: "✕", onclick: () => { p.stack.splice(i, 1); renderProfile(); } }) : null)));
  if (!chips.children.length) chips.append(el("p", { class: "note", text: `Nothing detected yet. ${BOT} scans your git repos every night; you can also add tech yourself.` }));
  st.append(chips);
  if (profEdit) {
    const add = el("input", { class: "inl", style: "width:min(340px,100%)", placeholder: "Add tech and press Enter (e.g. Docker)" });
    add.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && add.value.trim()) { p.stack.push({ name: add.value.trim(), kind: "" }); renderProfile(); $("#profile .inl")?.focus(); }
    });
    st.append(el("div", { class: "addrow" }, add));
  } else if (profAuto.stack.length) {
    st.append(el("p", { class: "note", text: "Cyan: found in your repos. Gold: added by you." }));
  }
  grid.append(st);

  // skills
  const sk = el("div", { class: "hud" }, el("h2", { text: "Skills" }));
  if (!p.skills.length && !profEdit) sk.append(el("p", { class: "note", text: "Add skills like DSA, Machine learning or Public speaking, with a level." }));
  p.skills.forEach((s, i) => sk.append(el("div", { class: "skill" },
    profEdit ? (() => { const n = el("input", { class: "inl", oninput: (e) => { s.name = e.target.value; } }); n.value = s.name; return n; })() : el("span", { text: s.name }),
    levelBar(s, profEdit),
    profEdit ? el("button", { class: "icon-btn danger", "aria-label": "Remove skill", onclick: () => { p.skills.splice(i, 1); renderProfile(); } }, icon(0xE74D)) : el("span"))));
  if (profEdit) sk.append(el("button", { class: "chip addrow", onclick: () => { p.skills.push({ name: "", level: 3, group: "" }); renderProfile(); } }, icon(0xE710), "Add skill"));
  grid.append(sk);

  // about
  const ab = el("div", { class: "hud" }, el("h2", { text: "About" }));
  if (profEdit) ab.append(input(p, "about", "", { area: true, ph: "A few lines about you" }), vaultSelect(p.resume_vault_id, "Resume", (v) => { p.resume_vault_id = v; }, "Resume (from your vault)"));
  else ab.append(el("p", { class: "note", style: "white-space:pre-wrap;color:var(--text)", text: p.about || "Nothing yet." }));
  grid.append(ab);

  // list sections
  for (const [key, cfg] of Object.entries(SECTIONS)) {
    if (key === "links" && !profEdit) continue;
    const sec = el("div", { class: "hud" + (key === "experience" ? " wide" : "") }, el("h2", { text: cfg.title }));
    const rows = p[key];
    if (!rows.length && !profEdit) sec.append(el("p", { class: "note", text: `No ${cfg.title.toLowerCase()} yet.` }));
    rows.forEach((row, i) => {
      if (profEdit) {
        const f = el("div", { class: "form-grid" }, ...cfg.fields.map(([k, l]) => input(row, k, l)));
        if (cfg.file) f.append(vaultSelect(row.vault_id, cfg.file, (v) => { row.vault_id = v; }));
        f.append(el("button", { class: "icon-btn danger", "aria-label": "Remove", onclick: () => { rows.splice(i, 1); renderProfile(); } }, icon(0xE74D)));
        sec.append(f);
      } else {
        const [k1, k2, k3, k4] = cfg.fields.map(([k]) => row[k]);
        const sub = [k2, k3, key === "education" ? k4 : null].filter(Boolean).join(" · ");
        const acts = el("div", { class: "acts" }, fileButton(row.vault_id),
          row.url ? el("button", { class: "chip", dataset: { url: row.url } }, icon(0xE71B), "Link") : null);
        sec.append(el("div", { class: "entry" }, el("b", { text: k1 || "(untitled)" }), acts,
          el("span", { class: "sub2", text: key === "experience" && k4 ? `${sub} · ${k4}` : sub })));
      }
    });
    if (profEdit) {
      sec.append(el("button", { class: "chip addrow", onclick: () => {
        rows.push(Object.fromEntries(cfg.fields.map(([k]) => [k, ""]))); renderProfile();
      } }, icon(0xE710), "Add"));
    }
    grid.append(sec);
  }

  // projects from your repos
  const pr = el("div", { class: "hud wide" }, el("h2", { text: "Projects (from your repos)" }));
  if (!profAuto.projects.length) pr.append(el("p", { class: "note", text: "No repos scanned yet." }));
  for (const r of profAuto.projects) {
    pr.append(el("div", { class: "entry" }, el("b", { text: r.name }),
      el("div", { class: "acts" }, r.remote ? el("button", { class: "chip", dataset: { url: r.remote.replace(/\.git$/, "") } }, icon(0xE71B), "Repo") : null),
      el("span", { class: "sub2", text: [r.stack.join(", "), `${r.commits} commits`, r.last_commit_t ? "last commit " + new Date(r.last_commit_t * 1000).toLocaleDateString() : ""].filter(Boolean).join(" · ") })));
  }
  grid.append(pr);

  box.replaceChildren(card, grid);
}

function startEdit() {
  draft = JSON.parse(JSON.stringify(prof));
  profEdit = true;
  renderProfile();
}

function saveProfile() {
  call("profile_save", { profile: draft }, (m) => {
    if (m.type === "profile") { prof = m.profile; profEdit = false; applyBot(prof.bot_name); renderProfile(); }
  });
}

function wireProfile() {}
