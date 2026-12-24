// Small markdown renderer for untrusted text. Everything is HTML-escaped first; only the tags
// written here can appear in the result, and links can only be http(s).
"use strict";
(() => {
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function inline(s) {
  const held = [];
  const hold = (html) => `\u0001${held.push(html) - 1}\u0001`;
  s = s.replace(/`([^`\n]+)`/g, (_, c) => hold(`<code>${c}</code>`));
  s = s.replace(/\[([^\]\n\u0001]+)\]\((https?:\/\/[^\s)\u0001]+)\)/g, (_, t, u) => hold(`<a href="${u}">${t}</a>`));
  s = s.replace(/https?:\/\/(?:(?!&quot;|&lt;|&gt;|&#39;)[^\s\u0001])+/g, (u) => {
    const tail = (u.match(/[.,;:!?)\]*]+$/) || [""])[0];
    const url = u.slice(0, u.length - tail.length);
    return hold(`<a href="${url}">${url}</a>`) + tail;
  });
  s = s.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>").replace(/__([^_\n]+)__/g, "<strong>$1</strong>");
  s = s.replace(/(^|[^*\w])\*([^*\n]+)\*/g, "$1<em>$2</em>");
  return s.replace(/\u0001(\d+)\u0001/g, (_, i) => held[+i]);
}

const cells = (row) => row.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
const isRule = (row) => /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/.test(row);

window.md = (text) => {
  const lines = esc(String(text).replace(/\u0001/g, "")).split(/\r?\n/);
  const out = [];
  let para = [], list = null;
  const flush = () => {
    if (para.length) { out.push(`<p>${para.map(inline).join("<br>")}</p>`); para = []; }
    if (list) { out.push(`</${list}>`); list = null; }
  };
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    let m;
    if (/^\s*```/.test(line)) {
      flush();
      const code = [];
      while (++i < lines.length && !/^\s*```/.test(lines[i])) code.push(lines[i]);
      out.push(`<pre><code>${code.join("\n")}</code></pre>`);
    } else if (line.includes("|") && i + 1 < lines.length && lines[i + 1].includes("|") && isRule(lines[i + 1])) {
      flush();
      const head = cells(line).map((c) => `<th>${inline(c)}</th>`).join("");
      const rows = [];
      for (i += 2; i < lines.length && lines[i].includes("|"); i++) {
        rows.push(`<tr>${cells(lines[i]).map((c) => `<td>${inline(c)}</td>`).join("")}</tr>`);
      }
      i--;
      out.push(`<div class="table"><table><tr>${head}</tr>${rows.join("")}</table></div>`);
    } else if ((m = line.match(/^\s*(?:([-*+])|\d+[.)])\s+(.*)$/))) {
      const tag = m[1] ? "ul" : "ol";
      if (para.length || list !== tag) flush();
      if (!list) { list = tag; out.push(`<${tag}>`); }
      out.push(`<li>${inline(m[2])}</li>`);
    } else if ((m = line.match(/^#{1,6}\s+(.*)$/))) {
      flush();
      out.push(`<h3>${inline(m[1])}</h3>`);
    } else if (!line.trim()) {
      flush();
    } else {
      if (list) flush();
      para.push(line);
    }
  }
  flush();
  return out.join("");
};
})();
