"use strict";
// Core view: Akshaya's reactor (a sphere of ~1600 sparks around a bright core, hung in a
// spider's web) plus the HUD cards around it. The sphere shows what Akshaya is doing:
//   standby  slow turn, soft breathing          thinking  sparks pull in, silk strands quiver
//   working  fast spin, an electric belt         speaking  the shell ripples with the words
//   needs you  gold                               offline   grey, dim, almost still
// Motion rules: values glide toward their targets (frame-rate independent), constant
// spin is linear, nothing flashes faster than a few times a second, and with reduced
// motion on it draws one still frame per state change.

const Core = (() => {
  const N = 1600;
  const COLORS = {
    standby: [255, 77, 106], think: [179, 140, 255], work: [255, 77, 106],
    speak: [255, 143, 163], needs: [255, 201, 77], off: [90, 104, 118], error: [255, 154, 61],
  };
  const TARGET = {   // spin speed, jitter, shell scale, core glow
    standby: [0.18, 0.012, 1.0, 0.75], think: [0.35, 0.03, 0.9, 1.0], work: [1.25, 0.02, 1.02, 1.0],
    speak: [0.5, 0.05, 1.0, 1.0], needs: [0.22, 0.015, 1.0, 0.85], off: [0.05, 0.0, 0.96, 0.18],
    error: [0.3, 0.05, 1.0, 0.7],
  };
  const reduce = matchMedia("(prefers-reduced-motion: reduce)");
  let canvas, ctx, w = 0, h = 0, dpr = 1;
  const pts = [];
  let mode = "standby", running = false, last = 0, t = 0, ry = 0;
  const cur = { speed: 0.18, jitter: 0.01, scale: 1, glow: 0.75, col: [255, 77, 106] };
  let spawn = 1, ripple = 0, flash = 0;
  let arcs = [], arcAt = 0;

  function init() {
    canvas = document.getElementById("coreCanvas");
    if (!canvas) return;
    ctx = canvas.getContext("2d");
    const golden = Math.PI * (3 - Math.sqrt(5));
    for (let i = 0; i < N; i++) {
      const y = 1 - (i / (N - 1)) * 2, r = Math.sqrt(1 - y * y), th = golden * i;
      pts.push({ x: Math.cos(th) * r, y, z: Math.sin(th) * r, s: Math.random() * 6.28, k: 0.6 + Math.random() * 0.8 });
    }
    new ResizeObserver(resize).observe(canvas);
    document.addEventListener("visibilitychange", kick);
    resize();
  }

  function resize() {
    if (!canvas) return;
    dpr = window.devicePixelRatio || 1;
    w = canvas.clientWidth; h = canvas.clientHeight;
    canvas.width = Math.max(1, w * dpr); canvas.height = Math.max(1, h * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    if (!running) frame(performance.now(), true);
  }

  function visible() {
    return canvas && !document.hidden && document.getElementById("view-core").classList.contains("on");
  }

  function kick() {
    if (reduce.matches) { frame(performance.now(), true); return; }
    if (!running && visible()) { running = true; last = performance.now(); requestAnimationFrame(loop); }
  }

  function loop(now) {
    if (!visible()) { running = false; return; }
    frame(now, false);
    requestAnimationFrame(loop);
  }

  const easeBack = (x) => { const c = 1.6; return 1 + (c + 1) * Math.pow(x - 1, 3) + c * Math.pow(x - 1, 2); };

  function frame(now, still) {
    if (!ctx || !w || !h) return;
    const dt = still ? 1 : Math.min(0.05, (now - last) / 1000);
    last = now;
    t += still ? 0 : dt;
    const k = still ? 1 : 1 - Math.exp(-dt * 3.5);          // glide toward targets
    const [ts, tj, tsc, tg] = TARGET[mode];
    cur.speed += (ts - cur.speed) * k; cur.jitter += (tj - cur.jitter) * k;
    cur.scale += (tsc - cur.scale) * k; cur.glow += (tg - cur.glow) * k;
    cur.col = cur.col.map((c, i) => c + (COLORS[mode][i] - c) * k);
    if (!still) {
      ry += cur.speed * dt;
      spawn = Math.min(1, spawn + dt / 1.3);
      ripple = Math.max(0, ripple - dt * 2.2);
      flash = Math.max(0, flash - dt * 2.5);
    }

    const cx = w / 2, cy = h / 2, R = Math.min(w, h) * 0.31;
    const breathe = reduce.matches ? 1 : 1 + 0.018 * Math.sin(t * 1.6);
    const think = mode === "think" ? (0.88 + 0.08 * Math.sin(t * 5)) : 1;
    const grow = reduce.matches ? 1 : Math.max(0.02, easeBack(spawn));
    const rad = R * cur.scale * breathe * grow * (mode === "think" ? think : 1);
    const cosY = Math.cos(ry), sinY = Math.sin(ry), tilt = 0.38 + 0.05 * Math.sin(t * 0.3);
    const cosX = Math.cos(tilt), sinX = Math.sin(tilt);
    const [r, g, b] = cur.col.map(Math.round);

    ctx.clearRect(0, 0, w, h);
    ctx.globalCompositeOperation = "lighter";

    // halo + core
    const glow = cur.glow + flash * 0.8;
    let gr = ctx.createRadialGradient(cx, cy, 0, cx, cy, rad * 1.35);
    gr.addColorStop(0, `rgba(${r},${g},${b},${0.10 * glow})`);
    gr.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = gr; ctx.fillRect(0, 0, w, h);
    const cr = rad * (0.30 + 0.04 * Math.sin(t * 2.2)) * (0.6 + 0.4 * glow) * grow;
    gr = ctx.createRadialGradient(cx, cy, 0, cx, cy, cr);
    gr.addColorStop(0, `rgba(255,255,255,${0.95 * glow})`);
    gr.addColorStop(0.35, `rgba(${Math.min(255, r + 120)},${Math.min(255, g + 30)},${Math.min(255, b + 10)},${0.75 * glow})`);
    gr.addColorStop(1, `rgba(${r},${g},${b},0)`);
    ctx.fillStyle = gr; ctx.beginPath(); ctx.arc(cx, cy, cr, 0, 6.2832); ctx.fill();

    // the shell: points bucketed by depth so we change fillStyle 4 times, not 1600
    const buckets = [[], [], [], []];
    const speakAmp = mode === "speak" ? 0.04 + ripple * 0.06 : ripple * 0.05;
    for (const p of pts) {
      const j = 1 + cur.jitter * Math.sin(t * 3 * p.k + p.s) + speakAmp * Math.sin(t * 9 + p.y * 7 + p.s);
      let x = p.x * j, y = p.y * j, z = p.z * j;
      const x1 = x * cosY - z * sinY, z1 = x * sinY + z * cosY;
      const y1 = y * cosX - z1 * sinX, z2 = y * sinX + z1 * cosX;
      const persp = 2.6 / (2.6 - z2);
      const depth = (z2 + 1) / 2;
      buckets[Math.min(3, (depth * 4) | 0)].push(cx + x1 * rad * persp, cy + y1 * rad * persp, persp);
    }
    for (let i = 0; i < 4; i++) {
      const a = 0.12 + i * 0.22, list = buckets[i];
      ctx.fillStyle = `rgba(${r},${g},${b},${a})`;
      for (let q = 0; q < list.length; q += 3) {
        const s = 0.9 + list[q + 2] * 0.9 + i * 0.25;
        ctx.fillRect(list[q] - s / 2, list[q + 1] - s / 2, s, s);
      }
    }

    // working: an electric belt racing round the equator
    if (cur.speed > 0.6 && !reduce.matches) {
      const a = Math.min(1, (cur.speed - 0.6) / 0.6);
      ctx.strokeStyle = `rgba(${r},${g},${b},${0.55 * a})`;
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      for (let i = 0; i <= 64; i++) {
        const th = ry * 2.2 + (i / 64) * Math.PI * 0.9;
        const x = Math.cos(th) * rad * 1.12, z = Math.sin(th) * rad * 1.12;
        const y1 = -z * sinX * 0.9;
        const jx = (Math.random() - 0.5) * 3, jy = (Math.random() - 0.5) * 3;
        i ? ctx.lineTo(cx + x + jx, cy + y1 + jy) : ctx.moveTo(cx + x, cy + y1);
      }
      ctx.stroke();
    }

    // thinking: lightning arcs jump across the shell (new ones ~8 times a second)
    if (mode === "think" && !reduce.matches && !still) {
      if (t > arcAt) {
        arcAt = t + 0.12;
        arcs = [];
        for (let i = 0; i < 3; i++) {
          // a strand of silk from the web onto the sphere, trembling
          const a1 = Math.random() * 6.28, rr = rad * 1.3;
          const x0 = cx + Math.cos(a1) * rr, y0 = cy + Math.sin(a1) * rr;
          const x1 = cx + Math.cos(a1) * rad * 0.5, y1 = cy + Math.sin(a1) * rad * 0.5;
          const s = (Math.random() - 0.5) * 18;
          const pts = [];
          for (let q = 0; q <= 12; q++) {
            const f = q / 12, bow = Math.sin(f * Math.PI) * s;
            pts.push([x0 + (x1 - x0) * f - Math.sin(a1) * bow, y0 + (y1 - y0) * f + Math.cos(a1) * bow]);
          }
          arcs.push(pts);
        }
      }
      for (const arc of arcs) {
        for (const [lw, al] of [[5, 0.12], [1.3, 0.9]]) {
          ctx.strokeStyle = lw > 2 ? `rgba(${r},${g},${b},${al})` : `rgba(244,246,255,${al})`;
          ctx.lineWidth = lw; ctx.beginPath();
          arc.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
          ctx.stroke();
        }
      }
    }

    // HUD rings around the sphere: tick marks and two arcs that turn slowly
    ctx.globalCompositeOperation = "source-over";
    const ringR = R * 1.32;
    // the web the reactor hangs in: spokes and a spiral of silk, turning very slowly
    {
      const n = 16, turn = reduce.matches ? 0 : t * 0.03;
      ctx.strokeStyle = "rgba(244,246,255,0.10)"; ctx.lineWidth = 0.8;
      ctx.beginPath();
      for (let i = 0; i < n; i++) {
        const a = turn + (i / n) * 6.2832;
        ctx.moveTo(cx + Math.cos(a) * rad * 1.02, cy + Math.sin(a) * rad * 1.02);
        ctx.lineTo(cx + Math.cos(a) * ringR * 1.55, cy + Math.sin(a) * ringR * 1.55);
      }
      for (const f of [1.1, 1.28, 1.46]) {
        for (let i = 0; i <= n; i++) {
          const a = turn + (i / n) * 6.2832, rr = ringR * f * (i % 2 ? 0.96 : 1);
          i ? ctx.lineTo(cx + Math.cos(a) * rr, cy + Math.sin(a) * rr) : ctx.moveTo(cx + Math.cos(a) * rr, cy + Math.sin(a) * rr);
        }
      }
      ctx.stroke();
    }
    ctx.strokeStyle = `rgba(${r},${g},${b},0.16)`; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.arc(cx, cy, ringR, 0, 6.2832); ctx.stroke();
    ctx.strokeStyle = `rgba(${r},${g},${b},0.35)`;
    for (let i = 0; i < 72; i++) {
      const a = (i / 72) * 6.2832, l = i % 6 ? 4 : 9;
      ctx.beginPath();
      ctx.moveTo(cx + Math.cos(a) * ringR, cy + Math.sin(a) * ringR);
      ctx.lineTo(cx + Math.cos(a) * (ringR + l), cy + Math.sin(a) * (ringR + l));
      ctx.stroke();
    }
    const spin = reduce.matches ? 0 : t * 0.25;
    ctx.lineWidth = 2.5; ctx.lineCap = "round";
    ctx.strokeStyle = `rgba(${r},${g},${b},0.7)`;
    ctx.beginPath(); ctx.arc(cx, cy, ringR + 16, spin, spin + 1.1); ctx.stroke();
    ctx.strokeStyle = "rgba(255,201,77,0.55)";
    ctx.beginPath(); ctx.arc(cx, cy, ringR + 16, spin + Math.PI, spin + Math.PI + 0.6); ctx.stroke();
    ctx.lineWidth = 1; ctx.strokeStyle = `rgba(${r},${g},${b},0.25)`;
    ctx.beginPath(); ctx.arc(cx, cy, ringR + 26, -spin * 1.6, -spin * 1.6 + 2.4); ctx.stroke();
  }

  return {
    init,
    kick,
    setMode(m) {
      if (!TARGET[m] || m === mode) return;
      mode = m;
      if (reduce.matches) frame(performance.now(), true);
    },
    pulse() { ripple = 1; },
    flash() { flash = 1; },
    spawn() { spawn = 0; kick(); },
    center() {
      const r = canvas.getBoundingClientRect();
      return [r.left + r.width / 2, r.top + r.height / 2];
    },
  };
})();

// ---- HUD cards around the core -------------------------------------------------------
const CoreHud = (() => {
  let statsTimer = 0;
  const log = [];

  function setBar(id, pct, hot) {
    const b = document.getElementById(id);
    if (!b) return;
    b.style.width = (pct == null ? 0 : Math.max(2, Math.min(100, pct))) + "%";
    b.classList.toggle("hot", !!hot);
  }

  function stats() {
    if (!bridge || !document.getElementById("view-core").classList.contains("on") || document.hidden) return;
    bridge.sysStats((j) => {
      const s = JSON.parse(j);
      $("#sysCpu").textContent = s.cpu == null ? "--" : Math.round(s.cpu) + "%";
      setBar("sysCpuBar", s.cpu, s.cpu > 85);
      if (s.mem) {
        $("#sysMem").textContent = `${s.mem.used_gb} / ${s.mem.total_gb} GB`;
        setBar("sysMemBar", s.mem.percent, s.mem.percent > 90);
      }
      if (s.battery && s.battery.percent != null) {
        $("#sysBat").textContent = s.battery.percent + "%" + (s.battery.plugged ? " · plugged" : "");
        setBar("sysBatBar", s.battery.percent, s.battery.percent < 20 && !s.battery.plugged);
      } else { $("#sysBat").textContent = "mains"; setBar("sysBatBar", 100); }
    });
  }

  function kv(box, rows) {
    box.replaceChildren(...rows.flatMap(([k, v, cls]) => [el("dt", { text: k }), el("dd", { class: cls || "", text: v })]));
  }

  function link(st, setup) {
    const box = $("#hudLink");
    if (!box) return;
    kv(box, [
      ["Daemon", st.offline ? "offline" : "online", st.offline ? "bad" : "ok"],
      ["Brain", st.privacy ? "local only" : "cloud + local", st.privacy ? "warn" : "ok"],
      ["Google", setup ? (setup.google ? "connected" : "not connected") : "…", setup && setup.google ? "ok" : "warn"],
      ["Phone", setup ? (setup.ntfy ? "alerts on" : "off") : "…", setup && setup.ntfy ? "ok" : ""],
    ]);
  }

  function today(b) {
    const box = $("#hudToday");
    if (!box || !b) return;
    const rows = [];
    if (b.calendar.ok) {
      const next = b.calendar.data.find((e) => e.all_day || (e.start || "") >= new Date().toISOString().slice(0, 16));
      rows.push(["Next", next ? `${next.all_day ? "today" : next.start.slice(11, 16)} ${next.summary}` : "nothing booked"]);
    }
    if (b.tasks.ok) rows.push(["Tasks", `${b.tasks.data.length} open`, b.tasks.data.length ? "" : "ok"]);
    if (b.leetcode.ok) {
      const p = b.leetcode.data[0];
      rows.push(["Streak", `${p.streak} days${p.submitted_today ? " · done" : ""}`, p.submitted_today ? "ok" : "warn"]);
    }
    if (b.github.ok) {
      const f = (b.github.data.failing_ci || []).length;
      rows.push(["CI", f ? `${f} failing` : "all green", f ? "bad" : "ok"]);
    }
    kv(box, rows.length ? rows : [["Today", "connect Google for more"]]);
  }

  function pending(n) {
    const s = $("#hudPending");
    if (!s) return;
    s.textContent = n || 0;
    s.parentElement.classList.toggle("gold", n > 0);
  }

  function addLog(ev, animate) {
    if (!ev || ev.type === "heartbeat") return;
    log.unshift(ev);
    log.length = Math.min(log.length, 7);
    const ul = $("#miniLog");
    if (!ul) return;
    ul.replaceChildren(...log.map((e, i) => el("li", { class: (e.ok === false || e.type === "error" ? "err" : "") + (i === 0 && animate ? " new" : "") },
      el("span", { class: "t", text: clock(e.ts) }), el("span", { text: e.human || e.summary || e.type }))));
  }

  function start() {
    clearInterval(statsTimer);
    stats();
    statsTimer = setInterval(stats, 2000);
  }

  return { start, link, today, pending, addLog };
})();

function tickClock() {
  const d = new Date();
  const c = document.getElementById("clock");
  if (!c) return;
  c.textContent = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
  document.getElementById("date").textContent = d.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" });
}
setInterval(tickClock, 1000);
document.addEventListener("DOMContentLoaded", () => { tickClock(); Core.init(); });
