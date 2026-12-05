/* Prototype 2: Native Interactive Rex Terminal */
(() => {
  'use strict';

  const engine = window.HouseIntentEngine;
  const win = document.getElementById('r-window');
  const out = document.getElementById('r-term-out');
  const form = document.getElementById('r-term-form');
  const input = document.getElementById('r-term-input');
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  let awaitingConfirm = false;

  // Subtle physical pitch on pointer hover
  if (win && !reduced) {
    win.addEventListener('pointermove', (e) => {
      const r = win.getBoundingClientRect();
      const nx = (e.clientX - r.left) / r.width - 0.5;
      const ny = (e.clientY - r.top) / r.height - 0.5;
      win.style.transform = `rotateX(${(-ny * 2.2).toFixed(2)}deg) rotateY(${(nx * 2.6).toFixed(2)}deg)`;
    });
    win.addEventListener('pointerleave', () => {
      win.style.transform = 'rotateX(0deg) rotateY(0deg)';
    });
  }

  function escapeHtml(s) {
    return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }

  function pushTurn(cmd, withChime = false) {
    const clean = cmd.trim();
    if (!clean) return;

    let res;
    if (awaitingConfirm && /^(yes|y|confirm|do it)$/i.test(clean)) {
      awaitingConfirm = false;
      res = {
        kind: 'executed',
        outcome: 'executed',
        confidence: 0.99,
        requests: 'confirmed',
        reply: 'Turned on the coffee maker.',
        calls: [{ domain: 'switch', service: 'turn_on', entity_ids: ['switch.demo_coffee_maker'], data: {} }],
      };
    } else if (awaitingConfirm && /^(no|n|cancel|stop)$/i.test(clean)) {
      awaitingConfirm = false;
      res = {
        kind: 'blocked',
        outcome: 'cancelled',
        confidence: 0.98,
        requests: 'cancelled',
        reply: 'Cancelled. Zero service calls sent.',
        calls: [],
      };
    } else {
      res = engine.evaluate(clean, 'living_room', 'riley');
      awaitingConfirm = Boolean(res.needsConfirm);
    }

    const cls = res.kind === 'blocked' ? 't-err'
      : res.kind === 'confirm' ? 't-warn'
        : res.kind === 'read' ? 't-info'
          : 't-ok';

    const lines = [`<div class="t-in">&gt; ${escapeHtml(clean)}</div>`];
    const confStr = res.kind === 'blocked' ? '0 jev calls' : `${res.requests.toLowerCase()}   p=${res.confidence.toFixed(2)}`;
    lines.push(`<div class="${cls}">  ${escapeHtml(res.outcome.toLowerCase().padEnd(10))} ${escapeHtml(confStr)}</div>`);

    if (res.calls && res.calls.length) {
      res.calls.forEach((c) => {
        const extra = Object.keys(c.data).length ? `  ${JSON.stringify(c.data)}` : '';
        lines.push(`<div class="t-sub">  call       ${escapeHtml(c.domain)}.${escapeHtml(c.service)} (${c.entity_ids.length} ${c.entity_ids.length === 1 ? 'entity' : 'entities'})${escapeHtml(extra)}</div>`);
      });
    } else if (res.read) {
      lines.push(`<div class="t-sub">  read       ${escapeHtml(JSON.stringify(res.read))}</div>`);
    }

    lines.push(`<div class="t-dim">  reply      ${escapeHtml(res.reply)}${awaitingConfirm ? '  [type yes / cancel]' : ''}</div>`);

    const block = document.createElement('div');
    block.className = 't-turn';
    block.innerHTML = lines.join('');
    out.appendChild(block);

    while (out.children.length > 5) out.removeChild(out.firstChild);
    out.scrollTop = out.scrollHeight;

    if (withChime) engine.playChime(res.kind);
  }

  form.addEventListener('submit', (e) => {
    e.preventDefault();
    pushTurn(input.value, true);
    input.value = '';
  });

  document.querySelectorAll('.r-hint').forEach((btn) => {
    btn.addEventListener('click', () => {
      pushTurn(btn.dataset.cmd, true);
      input.focus();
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

  // Seed with two clean real turns so the terminal looks alive on first paint
  pushTurn('Dim the living room lights to 30%', false);
  pushTurn('Unlock the front door', false);
})();
