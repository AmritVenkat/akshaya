// Quick note box opened from the robot menu. Enter saves (daemon `capture`, via the app), Esc closes.
"use strict";
const note = document.getElementById("note");
const send = (text) => window.__TAURI__.core.invoke("quick_note", { text }).catch(() => {});
note.addEventListener("keydown", (e) => {
  if (e.key === "Enter") send(note.value);
  if (e.key === "Escape") send("");
});
note.focus();
