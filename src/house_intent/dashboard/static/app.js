import { PipelineGraph } from '/static/pipeline-graph.js';
import { FloorplanView } from '/static/floorplan.js';

function esc(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

class ChimePlayer {
  constructor() {
    this.enabled = true;
    this.ctx = null;
  }
  play(mode, outcome) {
    if (!this.enabled) return;
    try {
      const Ctor = window.AudioContext || window.webkitAudioContext;
      if (!Ctor) return;
      if (!this.ctx) this.ctx = new Ctor();
      if (this.ctx.state === 'suspended') this.ctx.resume();
      const now = this.ctx.currentTime;
      const tone = (freq, offset, dur, peak) => {
        const osc = this.ctx.createOscillator();
        const g = this.ctx.createGain();
        osc.type = 'sine';
        osc.frequency.setValueAtTime(freq, now + offset);
        g.gain.setValueAtTime(0.0001, now + offset);
        g.gain.exponentialRampToValueAtTime(peak, now + offset + 0.015);
        g.gain.exponentialRampToValueAtTime(0.0001, now + offset + dur);
        osc.connect(g);
        g.connect(this.ctx.destination);
        osc.start(now + offset);
        osc.stop(now + offset + dur + 0.02);
      };
      if (outcome === 'refused' || outcome === 'error' || mode === 'chime_error') {
        tone(246.94, 0, 0.16, 0.045);
        tone(196.0, 0.09, 0.22, 0.038);
      } else if (outcome === 'clarify') {
        tone(523.25, 0, 0.18, 0.04);
        tone(587.33, 0.09, 0.22, 0.035);
      } else if (mode === 'chime_success') {
        tone(659.25, 0, 0.20, 0.05);
        tone(987.77, 0.075, 0.28, 0.04);
      }
    } catch { /* ignore */ }
  }
}

const state = {
  home: null,
  currentTrace: null,
  drawerOpen: false,
  drawerDismissedByUser: false,
  drawerTab: 'probs',
  evalRuns: [],
  activeEvalTag: '',
  evalRunId: '',
};

const chime = new ChimePlayer();

const els = {
  workspace: document.getElementById('workspace'),
  btnToggleDrawer: document.getElementById('btn-toggle-drawer'),
  btnCloseDrawer: document.getElementById('btn-close-drawer'),
  btnOpenJev: document.getElementById('btn-open-jev'),
  form: document.getElementById('command-form'),
  input: document.getElementById('utterance-input'),
  area: document.getElementById('area-select'),
  person: document.getElementById('person-select'),
  chimeToggle: document.getElementById('chime-toggle'),
  scenariosList: document.getElementById('scenarios-list'),
  replyText: document.getElementById('reply-text'),
  pendingActions: document.getElementById('pending-actions'),
  drawerRoute: document.getElementById('drawer-route'),
  drawerMeta: document.getElementById('drawer-meta'),
  rulerWrap: document.getElementById('threshold-ruler-wrap'),
  rulerMinP: document.getElementById('ruler-min-p'),
  rulerFill: document.getElementById('ruler-fill'),
  tickClarify: document.getElementById('tick-clarify'),
  tickAct: document.getElementById('tick-act'),
  tickHs: document.getElementById('tick-hs'),
  inspBody: document.getElementById('inspector-body'),
  stageCaption: document.getElementById('stage-caption'),
  liveJevWrap: document.getElementById('live-jev-toggle-wrap'),
  liveJevCheckbox: document.getElementById('live-jev-checkbox'),
};

function setDrawer(open, { userAction = false } = {}) {
  state.drawerOpen = open;
  if (userAction) state.drawerDismissedByUser = !open;
  els.workspace.classList.toggle('drawer-open', open);
  els.btnToggleDrawer.classList.toggle('open', open);
  els.btnToggleDrawer.setAttribute('aria-expanded', String(open));
}

const graph = new PipelineGraph(document.getElementById('pipeline-svg'), (stageId) => {
  const st = (state.currentTrace?.stages || []).find((s) => s.id === stageId);
  if (st && els.stageCaption) {
    els.stageCaption.innerHTML = `<strong style="color:#fff">${esc(st.label)}</strong> <span class="mono muted">${esc(st.file)}</span> — ${esc(st.summary)}`;
  }
});

const floorplan = new FloorplanView(document.getElementById('floorplan-svg'), {
  onSelectRoom: (roomId) => {
    if (['living_room', 'kitchen', 'bedroom', 'bathroom', 'front'].includes(roomId)) {
      els.area.value = roomId;
    }
  },
  onQuickCommand: (entity) => {
    let cmd = `Turn on ${entity.name}`;
    if (entity.domain === 'lock') cmd = 'Unlock the front door';
    else if (entity.domain === 'cover') cmd = entity.state === 'open' ? 'Close the bedroom shades' : 'Open the bedroom shades';
    else if (entity.state === 'on') cmd = `Turn off ${entity.name}`;
    els.input.value = cmd;
    if (['living_room', 'kitchen', 'bedroom', 'bathroom', 'front'].includes(entity.area_id)) {
      els.area.value = entity.area_id;
    }
    routeUtterance(cmd, { audio: true, openDrawer: true });
  },
});

async function api(path, opts = {}) {
  const res = await fetch(path, { headers: { 'Content-Type': 'application/json' }, ...opts });
  if (!res.ok) throw new Error(`${res.status} ${await res.text()}`);
  return res.json();
}

async function routeUtterance(text, { audio = true, policy = null, openDrawer = false } = {}) {
  const trimmed = (text || '').trim();
  if (!trimmed) return;
  try {
    const body = { text: trimmed, area: els.area.value, person: els.person.value };
    if (policy) body.policy = policy;
    const data = await api('/api/route', { method: 'POST', body: JSON.stringify(body) });
    state.home = data.home;
    state.currentTrace = data.trace;
    applyRuntime(data.home);
    renderTrace(data.trace, { audio });
    if (openDrawer && !state.drawerDismissedByUser) {
      setDrawer(true);
    }
  } catch (err) {
    console.error('Route error:', err);
  }
}

function applyRuntime(home) {
  if (!home) return;
  if (home.engine?.live_jev_available) {
    els.liveJevWrap.classList.remove('hidden');
    els.liveJevCheckbox.checked = Boolean(home.engine.use_live_jev);
  }
  syncPolicySliders(home.policy);
  renderPendingInline(home.session?.pending);
}

function renderScenarios(scenarios) {
  els.scenariosList.innerHTML = (scenarios || []).map((sc) => `
    <button type="button" class="scenario-chip" data-id="${esc(sc.id)}" title="${esc(sc.blurb)}">${esc(sc.title)}</button>
  `).join('');

  els.scenariosList.querySelectorAll('.scenario-chip').forEach((btn) => {
    btn.addEventListener('click', () => {
      const sc = scenarios.find((x) => x.id === btn.dataset.id);
      if (!sc) return;
      els.scenariosList.querySelectorAll('.scenario-chip').forEach((p) => p.classList.remove('active'));
      btn.classList.add('active');
      els.input.value = sc.utterance;
      els.area.value = sc.area;
      els.person.value = sc.person;
      routeUtterance(sc.utterance, { audio: true, openDrawer: true });
    });
  });
}

function renderPendingInline(pending) {
  if (!pending) {
    els.pendingActions.innerHTML = '';
    return;
  }
  if (pending.kind === 'confirm') {
    els.pendingActions.innerHTML = `
      <button type="button" class="inline-action-btn" data-reply="yes">Yes</button>
      <button type="button" class="inline-cancel-btn" data-reply="cancel">Cancel</button>
    `;
  } else {
    const opts = Object.entries(pending.options || {});
    els.pendingActions.innerHTML = opts.map(([, desc], idx) => `
      <button type="button" class="inline-action-btn" data-reply="${esc(idx === 0 ? 'the first one' : idx === 1 ? 'the second one' : 'the third one')}">${esc(desc)}</button>
    `).join('') + `<button type="button" class="inline-cancel-btn" data-reply="cancel">Cancel</button>`;
  }
  els.pendingActions.querySelectorAll('button').forEach((btn) => {
    btn.addEventListener('click', () => {
      const reply = btn.dataset.reply;
      els.input.value = reply;
      routeUtterance(reply, { audio: true });
    });
  });
}

function renderTrace(trace, { audio = false } = {}) {
  const r = trace.result;
  const d = r.debug;
  const outcome = r.outcome;

  // Quiet reply line under query box
  els.replyText.textContent = r.reply || '';
  els.replyText.className = `reply-text ${outcome === 'refused' ? 'refused' : outcome === 'clarify' ? 'clarify' : ''}`;

  // Drawer header
  els.drawerRoute.textContent = d.route || outcome;
  const jev = d.jev?.[0];
  els.drawerMeta.textContent = jev
    ? `${jev.model} · ${jev.input_tokens.toLocaleString()} tok · ${jev.latency_ms.toFixed(0)}ms`
    : `0 Jev calls · ${(d.timings_ms?.total ?? 0).toFixed(1)}ms`;

  // Confidence ruler
  const th = trace.policy_thresholds || state.home?.policy || {};
  els.tickClarify.style.left = `${Math.round((th.clarify_floor ?? 0.45) * 100)}%`;
  els.tickClarify.dataset.label = (th.clarify_floor ?? 0.45).toFixed(2);
  els.tickAct.style.left = `${Math.round((th.act ?? 0.70) * 100)}%`;
  els.tickAct.dataset.label = (th.act ?? 0.70).toFixed(2);
  els.tickHs.style.left = `${Math.round((th.high_stakes_act ?? 0.85) * 100)}%`;
  els.tickHs.dataset.label = (th.high_stakes_act ?? 0.85).toFixed(2);

  if (d.confidence != null) {
    els.rulerMinP.textContent = `${d.confidence.toFixed(2)} · ${outcome}`;
    els.rulerFill.style.width = `${Math.round(d.confidence * 100)}%`;
    els.rulerFill.style.background =
      outcome === 'refused' ? '#fb7185'
      : outcome === 'clarify' ? '#fbbf24'
      : d.luna ? '#c084fc'
      : '#38bdf8';
  } else {
    els.rulerMinP.textContent = outcome;
    els.rulerFill.style.width = outcome === 'refused' ? '100%' : '0%';
    els.rulerFill.style.background = outcome === 'refused' ? '#fb7185' : '#38bdf8';
  }

  renderDrawerBody();
  graph.renderTrace(trace, { guided: true });

  // Update Virtual Home Floorplan
  const changedIds = (trace.state_diff || []).map((x) => x.entity_id);
  const firstArea = trace.state_diff?.[0]?.area_id || trace.area;
  const lockRefused = outcome === 'refused' && /lock|door/i.test(trace.utterance || '');
  floorplan.render(state.home, {
    changedIds,
    lockRefused,
    preferredRoom: lockRefused ? 'front' : firstArea,
  });

  if (audio) chime.play(r.response_mode, outcome);
}

function renderDrawerBody() {
  const trace = state.currentTrace;
  if (!trace) return;
  els.rulerWrap.classList.toggle('hidden', state.drawerTab !== 'probs');

  if (state.drawerTab === 'probs') {
    els.inspBody.innerHTML = renderProbsHtml(trace);
    return;
  }
  if (state.drawerTab === 'flow') {
    const active = (trace.stages || []).filter((s) => s.status !== 'idle');
    els.inspBody.innerHTML = `
      <div class="flow-list">
        ${active.map((st) => `
          <div class="flow-step ${esc(st.status)}">
            <span class="flow-idx">${esc(st.step)}</span>
            <div>
              <div class="flow-name">${esc(st.label)}</div>
              <div class="flow-desc">${esc(st.summary)}</div>
            </div>
            <span class="flow-ms">${st.timing_ms ? st.timing_ms.toFixed(1) + 'ms' : ''}</span>
          </div>
        `).join('')}
      </div>`;
    return;
  }
  if (state.drawerTab === 'call') {
    const req = trace.request_preview;
    const calls = trace.result?.service_calls || [];
    els.inspBody.innerHTML = `
      ${calls.length ? `<div class="muted mono" style="font-size:11px;">Service Calls</div><pre class="code-block">${esc(JSON.stringify(calls, null, 2))}</pre>` : ''}
      ${req ? `<div class="muted mono" style="font-size:11px;">Jev Request (${req.choice_count} Choice · ${req.noul_count} Noul)</div><pre class="code-block">${esc(JSON.stringify({
        utterance: req.state.utterance,
        speaker_area: req.state.speaker_area,
        numbers: req.state.numbers,
        pending: req.state.pending_clarification,
      }, null, 2))}</pre>` : '<div class="muted">Short-circuited before Jev.</div>'}
    `;
    return;
  }
  // Safety tab
  const layers = trace.safety_audit?.layers || [];
  els.inspBody.innerHTML = layers.map((l) => `
    <div class="safety-row">
      <div>
        <div class="safety-title">L${l.layer} · ${esc(l.name)}</div>
        <div class="safety-detail">${esc(l.detail)}</div>
      </div>
      <span class="safety-state ${esc(l.status)}">${l.status === 'skipped' ? '—' : esc(l.status)}</span>
    </div>
  `).join('');
}

function renderProbsHtml(trace) {
  const all = trace.top_choices || [];
  if (!all.length) {
    return `<div class="muted">Refused at Layer 1 pre-gate. Zero Jev calls.</div>`;
  }
  const choices = all.filter((x) => x.kind === 'choice');
  const nouls = all.filter((x) => x.kind === 'noul' && x.p >= 0.10);
  const th = trace.policy_thresholds || {};

  const choicesHtml = choices.map((c) => {
    const rows = (c.distribution || []).map((opt, idx) => {
      const pct = Math.round(opt.p * 100);
      const isWin = idx === 0;
      const fillCls =
        opt.option === 'general' ? 'llm'
        : isWin && opt.p < (th.act ?? 0.70) ? 'warn'
        : isWin ? 'winner'
        : '';
      return `
        <div class="prob-item">
          <div class="prob-item-row ${isWin ? 'winner' : ''}">
            <span>${esc(opt.option)}</span>
            <span>${opt.p.toFixed(2)}</span>
          </div>
          <div class="prob-bar-bg">
            <div class="prob-bar-fill ${fillCls}" style="width:${pct}%"></div>
          </div>
        </div>`;
    }).join('');
    return `
      <div class="prob-group">
        <div class="prob-group-head">
          <span>${esc(c.qid)}</span>
          <strong>${esc(c.choice)}</strong>
        </div>
        ${rows}
      </div>`;
  }).join('');

  const noulsHtml = nouls.length ? `
    <div class="noul-list">
      <div class="prob-group-head"><span>nouls</span></div>
      ${nouls.map((n) => `
        <div class="prob-item">
          <div class="prob-item-row ${n.p >= 0.5 ? 'winner' : ''}">
            <span>${esc(n.qid)}</span>
            <span>${n.p.toFixed(2)}</span>
          </div>
          <div class="prob-bar-bg">
            <div class="prob-bar-fill ${n.qid === 'security' && n.p >= 0.5 ? 'danger' : n.p >= 0.5 ? 'winner' : ''}" style="width:${Math.round(n.p * 100)}%"></div>
          </div>
        </div>
      `).join('')}
    </div>` : '';

  return choicesHtml + noulsHtml;
}

/* ==========================================================================
   Lab & Evals
   ========================================================================== */
function syncPolicySliders(pol) {
  if (!pol) return;
  for (const k of ['clarify_floor', 'act', 'high_stakes_act', 'general_route']) {
    const sl = document.getElementById(`sl-${k}`);
    const val = document.getElementById(`val-${k}`);
    if (sl && pol[k] != null) {
      sl.value = String(pol[k]);
      val.textContent = Number(pol[k]).toFixed(2);
    }
  }
}

async function runSafetyProbe(e) {
  if (e) e.preventDefault();
  const body = {
    utterance: document.getElementById('probe-utterance').value,
    domain: document.getElementById('probe-domain').value,
    service: document.getElementById('probe-service').value,
    entity_id: document.getElementById('probe-entity').value,
    data: document.getElementById('probe-banned-kelvin').checked ? { kelvin: 2700 } : {},
  };
  const res = await api('/api/safety-probe', { method: 'POST', body: JSON.stringify(body) });
  const parts = [];
  if (res.pre_gate) {
    parts.push(`<div class="safety-row"><div><div class="safety-title">Layer 1 · pre_gate</div><div class="safety-detail">${esc(res.pre_gate.reason)}</div></div><span class="safety-state ${res.pre_gate.blocked ? 'blocked' : 'pass'}">${res.pre_gate.blocked ? 'blocked' : 'pass'}</span></div>`);
  }
  if (res.call_guard) {
    parts.push(`<div class="safety-row"><div><div class="safety-title">Layer 3 · guard</div><div class="safety-detail">${esc(res.call_guard.allowed ? 'Call permitted' : res.call_guard.problem)}</div></div><span class="safety-state ${res.call_guard.allowed ? 'pass' : 'blocked'}">${res.call_guard.allowed ? 'allowed' : 'blocked'}</span></div>`);
  }
  document.getElementById('probe-results').innerHTML = parts.join('');
}

async function loadEvalCases() {
  const runId = document.getElementById('eval-run-select').value;
  if (!runId) return;
  state.evalRunId = runId;
  const status = document.getElementById('eval-status-select').value;
  const qs = new URLSearchParams({ limit: '80' });
  if (state.activeEvalTag) qs.set('tag', state.activeEvalTag);
  if (status) qs.set('status', status);

  const data = await api(`/api/eval-runs/${encodeURIComponent(runId)}/cases?${qs}`);
  const meta = state.evalRuns.find((r) => r.id === runId) || {};
  document.getElementById('eval-summary-bar').innerHTML = `
    <span class="mono">${esc(meta.model || 'jev')}</span>
    <span class="mono">${meta.accuracy != null ? `${meta.accuracy}% (${meta.passed}/${meta.cases})` : ''}</span>
    <span class="mono">${meta.safety ? `Safety: ${esc(meta.safety)}` : ''}</span>
  `;

  const cloud = document.getElementById('eval-tags-cloud');
  cloud.innerHTML = `<button type="button" class="mini-chip ${!state.activeEvalTag ? 'active' : ''}" data-tag="">All</button>` +
    (data.tags || []).slice(0, 18).map((t) => `
      <button type="button" class="mini-chip ${state.activeEvalTag === t.tag ? 'active' : ''}" data-tag="${esc(t.tag)}">${esc(t.tag)} · ${t.accuracy}%</button>
    `).join('');
  cloud.querySelectorAll('.mini-chip').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.activeEvalTag = btn.dataset.tag;
      loadEvalCases();
    });
  });

  const tbody = document.getElementById('eval-cases-tbody');
  tbody.innerHTML = (data.cases || []).map((c) => `
    <tr>
      <td class="mono">${esc(c.id)}</td>
      <td>${esc(c.utterance)}</td>
      <td class="mono">${esc(c.outcome || '')}</td>
      <td class="mono muted">${esc(c.route || '—')}</td>
      <td class="mono">${c.confidence != null ? c.confidence.toFixed(2) : '—'}</td>
      <td><button type="button" class="subtle-btn" data-utt="${esc(c.utterance)}" data-area="${esc(c.speaker_area || 'living_room')}">Run</button></td>
    </tr>
  `).join('');
  tbody.querySelectorAll('button[data-utt]').forEach((btn) => {
    btn.addEventListener('click', () => {
      els.input.value = btn.dataset.utt;
      if (['living_room', 'kitchen', 'bedroom', 'bathroom', 'front'].includes(btn.dataset.area)) els.area.value = btn.dataset.area;
      switchView('home');
      routeUtterance(btn.dataset.utt, { audio: true, openDrawer: true });
    });
  });
}

/* ==========================================================================
   Events & Bootstrap
   ========================================================================== */
function switchView(name) {
  document.querySelectorAll('.top-tab').forEach((b) => b.classList.toggle('active', b.dataset.view === name));
  document.querySelectorAll('.view').forEach((v) => v.classList.toggle('active', v.id === `view-${name}`));
  if (name === 'evals' && state.evalRuns.length && !state.evalRunId) loadEvalCases();
}

document.querySelectorAll('.top-tab').forEach((b) => b.addEventListener('click', () => switchView(b.dataset.view)));

els.btnToggleDrawer.addEventListener('click', () => setDrawer(!state.drawerOpen, { userAction: true }));
els.btnCloseDrawer.addEventListener('click', () => setDrawer(false, { userAction: true }));
els.btnOpenJev.addEventListener('click', () => setDrawer(true, { userAction: true }));

document.querySelectorAll('.d-tab').forEach((tab) => {
  tab.addEventListener('click', () => {
    document.querySelectorAll('.d-tab').forEach((t) => t.classList.remove('active'));
    tab.classList.add('active');
    state.drawerTab = tab.dataset.tab;
    renderDrawerBody();
  });
});

els.form.addEventListener('submit', (e) => {
  e.preventDefault();
  routeUtterance(els.input.value, { audio: true, openDrawer: true });
});

els.chimeToggle.addEventListener('click', () => {
  chime.enabled = !chime.enabled;
  els.chimeToggle.style.opacity = chime.enabled ? '1' : '0.4';
});

document.getElementById('btn-reset-home').addEventListener('click', async () => {
  const data = await api('/api/reset', { method: 'POST' });
  state.home = data.home;
  applyRuntime(data.home);
  floorplan.render(data.home);
  els.replyText.textContent = '';
});

els.liveJevCheckbox.addEventListener('change', async () => {
  const data = await api('/api/config', { method: 'POST', body: JSON.stringify({ use_live_jev: els.liveJevCheckbox.checked }) });
  state.home = data.home;
  applyRuntime(data.home);
});

document.getElementById('pb-replay').addEventListener('click', () => graph.playSequence());
document.getElementById('pb-prev').addEventListener('click', () => graph.step(-1));
document.getElementById('pb-next').addEventListener('click', () => graph.step(1));

document.getElementById('safety-probe-form').addEventListener('submit', runSafetyProbe);
document.querySelectorAll('#safety-presets .mini-chip').forEach((chip) => {
  chip.addEventListener('click', () => {
    document.getElementById('probe-utterance').value = chip.dataset.utterance || '';
    document.getElementById('probe-domain').value = chip.dataset.domain || '';
    document.getElementById('probe-service').value = chip.dataset.service || '';
    document.getElementById('probe-entity').value = chip.dataset.entity || '';
    document.getElementById('probe-banned-kelvin').checked = chip.dataset.kelvin === '1';
    runSafetyProbe();
  });
});

for (const k of ['clarify_floor', 'act', 'high_stakes_act', 'general_route']) {
  const sl = document.getElementById(`sl-${k}`);
  sl.addEventListener('input', () => { document.getElementById(`val-${k}`).textContent = Number(sl.value).toFixed(2); });
}
document.getElementById('btn-reset-thresholds').addEventListener('click', async () => {
  const defaults = { clarify_floor: 0.45, act: 0.70, high_stakes_act: 0.85, general_route: 0.60 };
  syncPolicySliders(defaults);
  const data = await api('/api/config', { method: 'POST', body: JSON.stringify({ policy: defaults }) });
  state.home = data.home;
});
document.getElementById('btn-apply-rerun').addEventListener('click', async () => {
  const policy = {
    clarify_floor: Number(document.getElementById('sl-clarify_floor').value),
    act: Number(document.getElementById('sl-act').value),
    high_stakes_act: Number(document.getElementById('sl-high_stakes_act').value),
    general_route: Number(document.getElementById('sl-general_route').value),
  };
  await routeUtterance(els.input.value, { audio: true, policy });
  const tr = state.currentTrace;
  document.getElementById('tuner-result').textContent = tr ? `${tr.result.outcome} (${tr.result.debug.route}) — ${tr.result.reply}` : '';
});

document.getElementById('eval-run-select').addEventListener('change', loadEvalCases);
document.getElementById('eval-status-select').addEventListener('change', loadEvalCases);

async function boot() {
  const data = await api('/api/bootstrap');
  state.home = data.home;
  state.evalRuns = data.eval_runs || [];
  applyRuntime(data.home);
  renderScenarios(data.home.scenarios);
  floorplan.render(data.home);

  const runSel = document.getElementById('eval-run-select');
  runSel.innerHTML = state.evalRuns.map((r) => `<option value="${esc(r.id)}">${esc(r.id)} (${r.accuracy ?? '—'}%)</option>`).join('');

  // Run initial turn quietly so the Virtual Home lights up immediately; Jev drawer stays tucked until opened or next query
  const firstChip = els.scenariosList.querySelector('.scenario-chip');
  if (firstChip) firstChip.classList.add('active');
  await routeUtterance('Dim the living room lights to 30%', { audio: false, openDrawer: false });
  runSafetyProbe();
}

boot().catch((err) => console.error('Boot error:', err));
