"use strict";
// The opening, played once each time the window is created (about 3 s, click or any key
// skips it): two thunder flickers, a bolt cracks down, the hammer falls and lands with a
// shockwave and sparks, a ring of runes draws itself, AKSHAYA forges in, "Storm's ready."
// Then the reactor grows out of the impact point. Off when Windows animations are off.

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
    const ox = innerWidth / 2, oy = innerHeight * 0.44 + 85;       // where the hammer lands
    const ps = Array.from({ length: 140 }, () => {
      const a = Math.PI + Math.random() * Math.PI, v = 160 + Math.random() * 520;
      return { x: ox, y: oy, vx: Math.cos(a) * v, vy: Math.sin(a) * v * 0.9, life: 0.5 + Math.random() * 0.9, gold: Math.random() < 0.35 };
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
        p.vy += 900 * dt; p.vx *= 0.985;
        const x0 = p.x, y0 = p.y;
        p.x += p.vx * dt; p.y += p.vy * dt;
        const a = 1 - age / p.life;
        ctx.strokeStyle = p.gold ? `rgba(255,201,77,${a})` : `rgba(200,245,255,${a})`;
        ctx.lineWidth = 1.6;
        ctx.beginPath(); ctx.moveTo(x0, y0); ctx.lineTo(p.x, p.y); ctx.stroke();
      }
      if (alive && !done) raf = requestAnimationFrame(step);
      else ctx.clearRect(0, 0, innerWidth, innerHeight);
    };
    raf = requestAnimationFrame(step);
  }

  function bolt() {
    const svg = document.getElementById("introBolt");
    const ns = "http://www.w3.org/2000/svg";
    const x1 = innerWidth / 2, y1 = innerHeight * 0.44 - 60;
    const pts = boltPoints(x1 + (Math.random() - 0.5) * innerWidth * 0.3, -20, x1, y1, 32, 70);
    svg.replaceChildren();
    for (const cls of ["glow", "core"]) {
      const pl = document.createElementNS(ns, "polyline");
      pl.setAttribute("points", pts);
      pl.setAttribute("class", cls);
      svg.append(pl);
    }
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
    timers = [setTimeout(sparks, 950), setTimeout(finish, 3150)];
    intro.addEventListener("click", finish, { once: true });
    addEventListener("keydown", finish, true);
  }

  window.playIntro = play;
  document.addEventListener("DOMContentLoaded", play);
})();
