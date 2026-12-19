"use strict";
// The opening, played once each time the window is created (about 3 s, click or any key
// skips it): a spider drops on its silk thread and bounces, its eyes light up, it shoots
// web strands to the edges of the window, a web spins out round it, AKSHAYA drops in on
// threads, "Web's ready." Then the reactor grows from the centre. Off when Windows
// animations are off.

(() => {
  const intro = document.getElementById("intro");
  const reduce = matchMedia("(prefers-reduced-motion: reduce)");
  let timers = [], raf = 0, done = false;

  function sparks() {
    const c = document.getElementById("introSparks");
    const ctx = c.getContext("2d");
    const dpr = window.devicePixelRatio || 1;
    c.width = innerWidth * dpr; c.height = innerHeight * dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const ox = innerWidth / 2, oy = innerHeight * 0.44 - 10;       // the spider
    const ps = Array.from({ length: 140 }, () => {
      const a = Math.random() * Math.PI * 2, v = 120 + Math.random() * 380;
      return { x: ox, y: oy, vx: Math.cos(a) * v, vy: Math.sin(a) * v, life: 0.5 + Math.random() * 0.8, gold: Math.random() < 0.4 };
    });
    let last = performance.now(), age = 0;
    const step = (now) => {
      const dt = Math.min(0.04, (now - last) / 1000); last = now; age += dt;
      ctx.clearRect(0, 0, innerWidth, innerHeight);
      ctx.globalCompositeOperation = "lighter";
      let alive = 0;
      for (const p of ps) {
        if (age > p.life) continue;
        alive++;
        p.vy += 120 * dt; p.vx *= 0.97; p.vy *= 0.97;
        const x0 = p.x, y0 = p.y;
        p.x += p.vx * dt; p.y += p.vy * dt;
        const a = 1 - age / p.life;
        ctx.strokeStyle = p.gold ? `rgba(255,77,106,${a})` : `rgba(244,246,255,${a})`;
        ctx.lineWidth = 1.6;
        ctx.beginPath(); ctx.moveTo(x0, y0); ctx.lineTo(p.x, p.y); ctx.stroke();
      }
      if (alive && !done) raf = requestAnimationFrame(step);
      else ctx.clearRect(0, 0, innerWidth, innerHeight);
    };
    raf = requestAnimationFrame(step);
  }

  function bolt() {
    // web shots: strands from the spider out to the window's edges, then the web in the ring
    const svg = document.getElementById("introBolt");
    const ns = "http://www.w3.org/2000/svg";
    const x0 = innerWidth / 2, y0 = innerHeight * 0.44 - 10;
    const targets = [[0.02, 0.06], [0.98, 0.04], [0.0, 0.62], [1.0, 0.58], [0.18, 1.0], [0.84, 1.0]];
    svg.replaceChildren();
    targets.forEach(([fx, fy], i) => {
      for (const cls of ["glow", "core"]) {
        const ln = document.createElementNS(ns, "line");
        ln.setAttribute("x1", x0); ln.setAttribute("y1", y0);
        ln.setAttribute("x2", fx * innerWidth); ln.setAttribute("y2", fy * innerHeight);
        ln.setAttribute("class", cls);
        ln.style.animationDelay = `${1100 + i * 70}ms`;
        svg.append(ln);
      }
    });
    const spokes = document.querySelector("#intro .runes .spokes");
    const spiral = document.querySelector("#intro .runes .spiral");
    spokes.replaceChildren(); spiral.replaceChildren();
    const n = 14;
    for (let k = 0; k < n; k++) {
      const a = (k / n) * Math.PI * 2;
      const ln = document.createElementNS(ns, "line");
      ln.setAttribute("x1", 0); ln.setAttribute("y1", 0);
      ln.setAttribute("x2", Math.cos(a) * 150); ln.setAttribute("y2", Math.sin(a) * 150);
      spokes.append(ln);
    }
    [40, 62, 84, 106, 128, 148].forEach((r, i) => {
      const pg = document.createElementNS(ns, "polygon");
      const pts = [];
      for (let k = 0; k < n; k++) {
        const a = (k / n) * Math.PI * 2, rr = r * (k % 2 ? 0.95 : 1);
        pts.push(`${(Math.cos(a) * rr).toFixed(1)},${(Math.sin(a) * rr).toFixed(1)}`);
      }
      pg.setAttribute("points", pts.join(" "));
      pg.style.animationDelay = `${1350 + i * 90}ms`;
      spiral.append(pg);
    });
  }

  function finish() {
    if (done) return;
    done = true;
    timers.forEach(clearTimeout);
    cancelAnimationFrame(raf);
    intro.classList.add("leave");
    Core.spawn();
    setTimeout(() => { intro.classList.remove("play", "leave"); }, 480);
    removeEventListener("keydown", finish, true);
  }

  function play() {
    if (reduce.matches) return;
    done = false;
    intro.classList.remove("play", "leave");
    void intro.offsetWidth;                      // restart every animation
    bolt();
    intro.classList.add("play");
    timers = [setTimeout(sparks, 1050), setTimeout(finish, 3300)];
    intro.addEventListener("click", finish, { once: true });
    addEventListener("keydown", finish, true);
  }

  window.playIntro = play;
  document.addEventListener("DOMContentLoaded", play);
})();
