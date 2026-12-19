"use strict";
// Vault: your personal files (marksheets, certificates, IDs, resume…), encrypted.
// It opens only with your passcode. The passcode goes straight to the daemon (vault_unlock)
// and is never kept on this page: the field is cleared at once. Files are picked with the
// Windows file dialog (Python side) and encrypted into .akshaya\vault. The page never sees
// or sends file paths; Open goes through the bridge by id and decrypts a temporary copy that
// is wiped on Lock. Remove moves the encrypted file to vault\.trash.

let vault = { items: [], categories: [], total_bytes: 0 }, vaultCat = "All", vaultQuery = "", vaultEditing = null, vaultConfirm = null, vaultPicking = false;

const EXT = {
  pdf: [0xE8A5, "pdf"], png: [0xEB9F, "img"], jpg: [0xEB9F, "img"], jpeg: [0xEB9F, "img"], webp: [0xEB9F, "img"], heic: [0xEB9F, "img"],
  doc: [0xE8A5, "doc"], docx: [0xE8A5, "doc"], txt: [0xE8A5, "doc"], ppt: [0xE8A5, "doc"], pptx: [0xE8A5, "doc"], xls: [0xE8A5, "doc"], xlsx: [0xE8A5, "doc"],
  zip: [0xE7B8, ""], rar: [0xE7B8, ""], "7z": [0xE7B8, ""],
};

function size(n) {
  if (n < 1024) return n + " B";
  if (n < 1048576) return (n / 1024).toFixed(0) + " KB";
  if (n < 1073741824) return (n / 1048576).toFixed(1) + " MB";
  return (n / 1073741824).toFixed(2) + " GB";
}

let vaultState = null;

async function loadVault() {
  if (!bridge) return;
  const st = await once("vault_status", {});
  if (st.type !== "vault_status") { $("#vault").replaceChildren(problem({ error: st.message })); return; }
  vaultState = st;
  if (!st.unlocked) { renderLock(); return; }
  const r = await once("vault_list", {});
  if (r.type !== "vault") { if (/locked/i.test(r.message || "")) { vaultState.unlocked = false; renderLock(); } else $("#vault").replaceChildren(problem({ error: r.message })); return; }
  vault = r;
  renderVault();
}

function passField(label, id) {
  return el("label", { class: "field" }, label,
    el("input", { id, type: "password", autocomplete: "off", spellcheck: "false", maxlength: "200" }));
}

function renderLock() {
  // the locked door: set a passcode the first time, otherwise unlock
  const first = !vaultState.set_up;
  $("#vaultAdd").hidden = true; $("#vaultLock").hidden = true; $("#vaultSearch").closest("label").hidden = true;
  $("#vaultCats").replaceChildren();
  $("#vaultSub").textContent = first
    ? "Choose a passcode. Your files are encrypted with it, and nobody, Akshaya included, can open them without it."
    : "Locked. Your files are encrypted on this laptop.";
  const msg = el("p", { class: "vlock-msg", role: "status" });
  const fields = first ? [passField("New passcode", "vp1"), passField("Type it again", "vp2")] : [passField("Passcode", "vp1")];
  const go = el("button", { class: "btn yes", type: "submit" }, icon(first ? 0xE72E : 0xE785), first ? "Lock my vault" : "Unlock");
  const form = el("form", { class: "hud vlock", onsubmit: (e) => {
    e.preventDefault();
    const a = $("#vp1").value, b = first ? $("#vp2").value : a;
    $("#vp1").value = ""; if (first) $("#vp2").value = "";        // never keep it on the page
    if (first && a !== b) { msg.textContent = "Those two don't match. Type the same passcode twice."; return; }
    go.disabled = true; msg.textContent = first ? "Encrypting…" : "Checking…";
    call(first ? "vault_setup" : "vault_unlock", { passcode: a }, (m) => {
      go.disabled = false;
      if (m.type === "vault_status") { msg.textContent = ""; loadVault(); }
      else { msg.textContent = m.message || "That didn't work."; $("#vp1").focus(); }
    });
  } },
    el("div", { class: "vlock-icon" }, icon(0xE72E)),
    el("h2", { text: first ? "Set your vault passcode" : "Vault locked" }),
    ...fields, go, msg,
    el("p", { class: "vlock-note", text: first
      ? "There is no reset. If you forget the passcode, the files cannot be recovered."
      : `Locks itself after ${vaultState.auto_lock_minutes} minutes without use.` }));
  $("#vault").replaceChildren(form);
  if (vaultState.wait) { msg.textContent = `Too many wrong tries. Wait ${vaultState.wait} s.`; }
  setTimeout(() => $("#vp1")?.focus(), 50);
}

function lockVault() {
  call("vault_lock", {}, () => { vault = { items: [], categories: [], total_bytes: 0 }; loadVault(); });
}

function shown() {
  const q = vaultQuery.toLowerCase();
  return vault.items.filter((f) =>
    (vaultCat === "All" || (vaultCat === "Starred" ? f.starred : f.category === vaultCat)) &&
    (!q || [f.title, f.name, f.category, f.note, ...(f.tags || [])].join(" ").toLowerCase().includes(q)));
}

function renderVault() {
  $("#vaultAdd").hidden = false; $("#vaultLock").hidden = false; $("#vaultSearch").closest("label").hidden = false;
  const counts = {};
  for (const f of vault.items) counts[f.category] = (counts[f.category] || 0) + 1;
  const cats = ["All", "Starred", ...vault.categories];
  $("#vaultCats").replaceChildren(...cats.map((c) => {
    const n = c === "All" ? vault.items.length : c === "Starred" ? vault.items.filter((f) => f.starred).length : counts[c] || 0;
    return el("button", { class: "chip", role: "tab", "aria-pressed": c === vaultCat ? "true" : "false", onclick: () => { vaultCat = c; renderVault(); } },
      c === "Starred" ? icon(0xE735) : null, c, el("b", { text: String(n) }));
  }));
  $("#vaultSub").textContent = vault.items.length
    ? `${vault.items.length} file${vault.items.length === 1 ? "" : "s"} · ${size(vault.total_bytes)} · encrypted on this laptop, never sent to any AI.`
    : "Marksheets, certificates, IDs and anything else, encrypted on this laptop.";

  const list = shown();
  const box = $("#vault");
  const picker = vaultPicking ? el("div", { class: "vconfirm", style: "margin:4px 0 6px" }, el("span", { text: "Add to which folder?" }),
    ...vault.categories.map((c) => el("button", { class: "chip", text: c, onclick: () => { vaultPicking = false; renderVault(); addFiles(c); } })),
    el("button", { class: "btn ghost", text: "Cancel", onclick: () => { vaultPicking = false; renderVault(); } })) : null;
  if (!list.length) {
    box.replaceChildren(el("div", { class: "vempty" }, icon(0xE8B7),
      el("p", { text: vault.items.length ? "No files match." : "Your vault is empty." }),
      el("button", { class: "btn yes", onclick: () => addFiles() }, icon(0xE710), vaultCat === "All" || vaultCat === "Starred" ? "Add files" : `Add to ${vaultCat}`)));
    if (picker) box.prepend(picker);
    return;
  }
  box.replaceChildren(...[picker, el("div", { class: "vgrid" }, list.map(fileCard))].filter(Boolean));
}

function fileCard(f) {
  const ext = (f.ext || "").replace(".", "");
  const [ic, kind] = EXT[ext] || [0xE7C3, ""];
  const card = el("div", { class: "hud vfile", tabindex: "0", title: "Double-click to open",
    ondblclick: () => openFile(f.id),
    onkeydown: (e) => { if (e.key === "Enter" && e.target === card) openFile(f.id); } },
    el("div", { class: "vicon " + kind }, icon(ic), el("span", { text: ext.toUpperCase().slice(0, 4) })),
    el("div", { class: "vname", text: f.title || f.name }),
    el("div", { class: "vmeta", text: `${f.category} · ${size(f.size)} · ${(f.added || "").slice(0, 10)}` }),
    (f.tags || []).length ? el("div", { class: "vtags" }, f.tags.map((t) => el("span", { text: t }))) : el("div"));

  if (vaultEditing === f.id) {
    const d = { name: f.title || f.name, category: f.category, tags: (f.tags || []).join(", "), note: f.note || "" };
    const cat = el("select", { class: "inl", onchange: (e) => { d.category = e.target.value; } },
      ...vault.categories.map((c) => { const o = el("option", { value: c, text: c }); if (c === f.category) o.selected = true; return o; }));
    card.append(el("div", { class: "form-grid", style: "grid-column:1/-1" },
      input(d, "name", "Name"), el("label", { class: "field" }, "Category", cat), input(d, "tags", "Tags (comma separated)"),
      el("div", { class: "actions" },
        el("button", { class: "btn yes", text: "Save", onclick: () => {
          call("vault_update", { id: f.id, changes: { name: d.name, category: d.category, tags: d.tags.split(",").map((t) => t.trim()).filter(Boolean) } },
            () => { vaultEditing = null; loadVault(); });
        } }),
        el("button", { class: "btn no", text: "Cancel", onclick: () => { vaultEditing = null; renderVault(); } }))));
    return card;
  }

  if (vaultConfirm === f.id) {
    card.append(el("div", { class: "vconfirm" }, el("span", { text: "Move to the vault trash?" }),
      el("button", { class: "btn no", text: "Move", onclick: () => call("vault_remove", { id: f.id }, () => { vaultConfirm = null; loadVault(); }) }),
      el("button", { class: "btn ghost", text: "Keep", onclick: () => { vaultConfirm = null; renderVault(); } })));
    return card;
  }

  card.append(el("div", { class: "vacts" },
    el("button", { class: "open", text: "Open", onclick: () => openFile(f.id) }),
    el("button", { class: "icon-btn star" + (f.starred ? " on" : ""), "aria-label": f.starred ? "Unstar" : "Star", title: "Star",
      onclick: () => call("vault_update", { id: f.id, changes: { starred: !f.starred } }, loadVault) }, icon(f.starred ? 0xE735 : 0xE734)),
    el("button", { class: "icon-btn", "aria-label": "Edit", title: "Rename, move or tag", onclick: () => { vaultEditing = f.id; renderVault(); } }, icon(0xE70F)),
    el("button", { class: "icon-btn danger", "aria-label": "Remove", title: "Remove", onclick: () => { vaultConfirm = f.id; renderVault(); } }, icon(0xE74D))));
  return card;
}

function openFile(itemId) {
  const id = String(++rid);
  pending.set(id, (m) => {
    if (m.type === "error") { if (/locked/i.test(m.message || "")) loadVault(); else $("#vaultSub").textContent = "Couldn't open: " + m.message; }
  });
  bridge.openVault(id, itemId);
}

function addFiles(chosen) {
  const cat = chosen || (vaultCat === "All" || vaultCat === "Starred" ? "" : vaultCat);
  if (!cat) { vaultPicking = true; renderVault(); return; }
  const id = String(++rid);
  pending.set(id, (m) => {
    if (m.type === "vault_added") { vaultCat = m.added[0]?.category || vaultCat; loadVault(); }
    else if (m.type === "error") { if (/locked/i.test(m.message || "")) loadVault(); else $("#vaultSub").textContent = "Couldn't add: " + m.message; }
  });
  bridge.vaultAdd(id, cat);
}

function wireVault() {
  $("#vaultAdd").addEventListener("click", () => addFiles());
  $("#vaultLock").addEventListener("click", lockVault);
  $("#vaultSearch").addEventListener("input", (e) => { vaultQuery = e.target.value; renderVault(); });
}
