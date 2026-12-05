/* Prototype 1: Precision 3D Perspective Grid + Physical Optical Prism Refraction */
(() => {
  'use strict';

  const engine = window.HouseIntentEngine;
  const canvas = document.getElementById('prism-canvas');
  const ctx = canvas.getContext('2d');
  const readout = document.getElementById('v-readout');
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  let mode = 'executed'; // executed | blocked | confirm
  let mx = 0;
  let targetMx = 0;
  let t = 0;
  let flash = 0;

  function resize() {
    const rect = canvas.getBoundingClientRect();
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.max(1, Math.floor(rect.width * dpr));
    canvas.height = Math.max(1, Math.floor(rect.height * dpr));
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  function draw() {
    const w = canvas.clientWidth;
    const h = canvas.clientHeight;
    ctx.clearRect(0, 0, w, h);

    mx += (targetMx - mx) * 0.06;
    const cx = w * 0.5 + mx * 22;
    const cy = h * 0.52;

    // 1. Perspective architectural floor grid (dimensional depth without clutter)
    const horizon = h * 0.52;
    ctx.strokeStyle = 'rgba(255,255,255,0.055)';
    ctx.lineWidth = 1;

    // Horizontal receding lines
    for (let i = 1; i <= 7; i++) {
      const k = Math.pow(i / 7, 1.85);
      const y = horizon + k * (h - horizon);
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(w, y);
      ctx.stroke();
    }

    // Converging perspective rays
    const vpX = w * 0.5 - mx * 36;
    for (let i = -8; i <= 8; i++) {
      ctx.beginPath();
      ctx.moveTo(vpX + i * 32, horizon);
      ctx.lineTo(vpX + i * 195, h);
      ctx.stroke();
    }

    // 2. Incoming coherent white light beam (from left edge into prism)
    const prismSize = Math.min(w, h) * 0.25;
    const topX = cx;
    const topY = cy - prismSize * 0.92;
    const rightX = cx + prismSize * 0.96;
    const leftX = cx - prismSize * 0.96;
    const baseY = cy + prismSize * 0.72;

    const hitX = cx - prismSize * 0.42;
    const hitY = cy + prismSize * 0.04;

    const inGrad = ctx.createLinearGradient(0, hitY + 26, hitX, hitY);
    inGrad.addColorStop(0, 'rgba(255,255,255,0)');
    inGrad.addColorStop(0.55, 'rgba(255,255,255,0.35)');
    inGrad.addColorStop(1, 'rgba(255,255,255,0.95)');
    ctx.strokeStyle = inGrad;
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(0, hitY + 28);
    ctx.lineTo(hitX, hitY);
    ctx.stroke();

    // 3. Refracted dispersion fan exiting right side of prism
    const exitX = cx + prismSize * 0.36;
    const exitY = cy + prismSize * 0.02;

    if (mode === 'blocked') {
      // Clean reflection back + thin crimson optical stop plane
      const stopX = cx - prismSize * 1.38;
      const sGrad = ctx.createLinearGradient(stopX, cy - 110, stopX, cy + 110);
      sGrad.addColorStop(0, 'rgba(244,63,94,0)');
      sGrad.addColorStop(0.5, `rgba(244,63,94,${0.85 + flash * 0.15})`);
      sGrad.addColorStop(1, 'rgba(244,63,94,0)');
      ctx.strokeStyle = sGrad;
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      ctx.moveTo(stopX, cy - 110);
      ctx.lineTo(stopX, cy + 110);
      ctx.stroke();

      // Subtle deflected white reflection
      const refGrad = ctx.createLinearGradient(stopX, hitY + 12, 0, hitY - 46);
      refGrad.addColorStop(0, 'rgba(244,63,94,0.65)');
      refGrad.addColorStop(1, 'rgba(244,63,94,0)');
      ctx.strokeStyle = refGrad;
      ctx.lineWidth = 1.4;
      ctx.beginPath();
      ctx.moveTo(stopX, hitY + 12);
      ctx.lineTo(0, hitY - 48);
      ctx.stroke();
    } else {
      // Optical dispersion fan (subtle, razor-sharp Vercel spectrum)
      const spectrum = mode === 'confirm'
        ? [
            ['251, 191, 36', -24],
            ['255, 255, 255', 0],
            ['245, 158, 11', 26],
          ]
        : [
            ['56, 189, 248', -42],
            ['129, 140, 248', -16],
            ['255, 255, 255', 6],
            ['52, 211, 153', 32],
          ];

      // Subtle volumetric dispersion cone fill
      const fanGrad = ctx.createLinearGradient(exitX, exitY, w, exitY);
      fanGrad.addColorStop(0, 'rgba(255,255,255,0.12)');
      fanGrad.addColorStop(0.45, mode === 'confirm' ? 'rgba(251,191,36,0.06)' : 'rgba(125,211,252,0.06)');
      fanGrad.addColorStop(1, 'rgba(0,0,0,0)');
      ctx.fillStyle = fanGrad;
      ctx.beginPath();
      ctx.moveTo(exitX, exitY - 6);
      ctx.lineTo(w, exitY - 68);
      ctx.lineTo(w, exitY + 74);
      ctx.lineTo(exitX, exitY + 6);
      ctx.closePath();
      ctx.fill();

      // Individual crisp refracted rays
      spectrum.forEach(([rgb, spread], idx) => {
        const wave = Math.sin(t * 1.4 + idx) * 2;
        const rGrad = ctx.createLinearGradient(exitX, exitY, w, exitY + spread * 1.9);
        rGrad.addColorStop(0, `rgba(${rgb}, 0.85)`);
        rGrad.addColorStop(0.6, `rgba(${rgb}, 0.35)`);
        rGrad.addColorStop(1, `rgba(${rgb}, 0)`);
        ctx.strokeStyle = rGrad;
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.moveTo(exitX, exitY + (idx - 1.5) * 3);
        ctx.lineTo(w, exitY + spread * 1.9 + wave);
        ctx.stroke();
      });

      // Internal glass beam connecting entry -> exit
      ctx.strokeStyle = 'rgba(255,255,255,0.45)';
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      ctx.moveTo(hitX, hitY);
      ctx.lineTo(exitX, exitY);
      ctx.stroke();
    }

    // 4. 3D Dimensional Glass Pyramid / Prism (crisp facets, specular rim, floor reflection)
    // Floor reflection
    const reflGrad = ctx.createLinearGradient(cx, baseY, cx, baseY + prismSize * 0.55);
    reflGrad.addColorStop(0, 'rgba(255,255,255,0.07)');
    reflGrad.addColorStop(1, 'rgba(255,255,255,0)');
    ctx.fillStyle = reflGrad;
    ctx.beginPath();
    ctx.moveTo(leftX, baseY);
    ctx.lineTo(rightX, baseY);
    ctx.lineTo(cx, baseY + prismSize * 0.45);
    ctx.closePath();
    ctx.fill();

    // Left sunlit glass facet
    const ridgeX = cx + mx * 16 + prismSize * 0.14;
    const fLeft = ctx.createLinearGradient(leftX, topY, ridgeX, baseY);
    fLeft.addColorStop(0, 'rgba(255,255,255,0.16)');
    fLeft.addColorStop(1, 'rgba(255,255,255,0.025)');
    ctx.fillStyle = fLeft;
    ctx.beginPath();
    ctx.moveTo(topX, topY);
    ctx.lineTo(ridgeX, baseY);
    ctx.lineTo(leftX, baseY);
    ctx.closePath();
    ctx.fill();

    // Right deep obsidian facet
    const fRight = ctx.createLinearGradient(ridgeX, topY, rightX, baseY);
    fRight.addColorStop(0, 'rgba(255,255,255,0.07)');
    fRight.addColorStop(1, 'rgba(255,255,255,0.01)');
    ctx.fillStyle = fRight;
    ctx.beginPath();
    ctx.moveTo(topX, topY);
    ctx.lineTo(rightX, baseY);
    ctx.lineTo(ridgeX, baseY);
    ctx.closePath();
    ctx.fill();

    // Crisp outer edges + inner 3D ridge
    ctx.strokeStyle = 'rgba(255,255,255,0.52)';
    ctx.lineWidth = 1.1;
    ctx.beginPath();
    ctx.moveTo(topX, topY);
    ctx.lineTo(rightX, baseY);
    ctx.lineTo(leftX, baseY);
    ctx.closePath();
    ctx.stroke();

    ctx.strokeStyle = 'rgba(255,255,255,0.22)';
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(topX, topY);
    ctx.lineTo(ridgeX, baseY);
    ctx.stroke();

    flash *= 0.92;
    if (!reduced) {
      t += 0.015;
      requestAnimationFrame(draw);
    }
  }

  canvas.addEventListener('pointermove', (e) => {
    const r = canvas.getBoundingClientRect();
    targetMx = ((e.clientX - r.left) / r.width - 0.5) * 2;
  }, { passive: true });
  canvas.addEventListener('pointerleave', () => { targetMx = 0; });

  function selectCommand(cmd, area, playSound = false) {
    const res = engine.evaluate(cmd, area, 'riley');
    mode = res.kind;
    flash = 1;

    if (res.kind === 'blocked') {
      readout.innerHTML = '<code>refused · Layer 1 pre-gate (0 Jev calls)</code>';
    } else if (res.kind === 'confirm') {
      readout.innerHTML = '<code>confirm · switch.demo_coffee_maker (p = 0.81 &lt; 0.85)</code>';
    } else if (res.visual && res.visual.kelvin) {
      readout.innerHTML = `<code>light.turn_on(light.bedroom_group, color_temp_kelvin=${res.visual.kelvin})</code>`;
    } else {
      readout.innerHTML = '<code>light.turn_on(6 dimmable @ 30%, 3 on/off)</code>';
    }

    if (playSound) engine.playChime(res.kind);
    if (reduced) draw();
  }

  document.querySelectorAll('.v-tab').forEach((tab) => {
    tab.addEventListener('click', () => {
      document.querySelectorAll('.v-tab').forEach((el) => {
        el.classList.remove('active');
        el.setAttribute('aria-selected', 'false');
      });
      tab.classList.add('active');
      tab.setAttribute('aria-selected', 'true');
      selectCommand(tab.dataset.cmd, tab.dataset.area, true);
    });
  });

  document.querySelectorAll('[data-copy]').forEach((btn) => {
    btn.addEventListener('click', () => {
      engine.copy(btn.dataset.copy, () => {
        const orig = btn.textContent;
        btn.textContent = 'Copied';
        setTimeout(() => { btn.textContent = orig; }, 1600);
      });
    });
  });

  window.addEventListener('resize', resize);
  resize();
  draw();
})();
