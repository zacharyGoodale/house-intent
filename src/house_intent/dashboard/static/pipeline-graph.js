/**
 * Interactive SVG Pipeline Flow Graph (Railway × Vercel × Antigravity)
 * Renders the 7 core stages + 3 branching lanes with animated traveling packets.
 */

const SVG_NS = 'http://www.w3.org/2000/svg';

// Node coordinates inside compact viewBox 0 0 920 390
export const GRAPH_NODES = [
  // Top Primary Spine (left -> right)
  { id: 'ingress',         x: 24,  y: 36,  w: 158, h: 70, lane: 'main',   icon: 'mic' },
  { id: 'extract_pregate', x: 214, y: 36,  w: 170, h: 70, lane: 'main',   icon: 'shield' },
  { id: 'request_builder', x: 416, y: 36,  w: 170, h: 70, lane: 'main',   icon: 'layers' },
  { id: 'jev',             x: 618, y: 36,  w: 184, h: 70, lane: 'main',   icon: 'cpu' },

  // Middle Decision Spine (right -> left / cascade)
  { id: 'policy',          x: 618, y: 156, w: 184, h: 74, lane: 'main',   icon: 'branch' },
  { id: 'safety_guard',    x: 344, y: 156, w: 196, h: 74, lane: 'main',   icon: 'lock' },
  { id: 'execute_iot',     x: 42,  y: 156, w: 222, h: 74, lane: 'main',   icon: 'zap' },

  // Bottom Branch Lanes (Read-Only Service, Pending Session Loop, Luna / Hermes LLM)
  { id: 'read_service',    x: 84,  y: 292, w: 214, h: 70, lane: 'branch', icon: 'book' },
  { id: 'pending_slot',    x: 356, y: 292, w: 214, h: 70, lane: 'branch', icon: 'clock' },
  { id: 'luna',            x: 628, y: 292, w: 214, h: 70, lane: 'branch', icon: 'spark' },
];

const NODE_MAP = Object.fromEntries(GRAPH_NODES.map((n) => [n.id, n]));

// Curved SVG connector definitions
const GRAPH_EDGES = [
  { id: 'e_in_ex',      from: 'ingress',         to: 'extract_pregate', path: 'M 182 71 L 214 71' },
  { id: 'e_ex_rb',      from: 'extract_pregate', to: 'request_builder', path: 'M 384 71 L 416 71' },
  { id: 'e_rb_jev',     from: 'request_builder', to: 'jev',             path: 'M 586 71 L 618 71' },
  { id: 'e_jev_pol',    from: 'jev',             to: 'policy',          path: 'M 710 106 L 710 156' },
  { id: 'e_pol_guard',  from: 'policy',          to: 'safety_guard',    path: 'M 618 193 L 540 193' },
  { id: 'e_guard_exec', from: 'safety_guard',    to: 'execute_iot',     path: 'M 344 193 L 264 193' },

  // Short-circuit Layer 1 Pre-Gate block -> Safety Guard
  { id: 'e_pre_block',  from: 'extract_pregate', to: 'safety_guard',    path: 'M 299 106 C 299 136, 442 128, 442 156', kind: 'block' },

  // Branch from Policy -> Read-Only Service -> Execute/Reply
  { id: 'e_pol_read',   from: 'policy',          to: 'read_service',    path: 'M 646 230 C 646 266, 191 254, 191 292', kind: 'read' },
  { id: 'e_read_exec',  from: 'read_service',    to: 'execute_iot',     path: 'M 153 292 C 153 262, 153 254, 153 230', kind: 'read' },

  // Branch from Policy -> Pending Session Loop (Clarify / Confirm)
  { id: 'e_pol_pend',   from: 'policy',          to: 'pending_slot',    path: 'M 684 230 C 684 268, 463 258, 463 292', kind: 'warn' },

  // Branch from Policy -> Luna / Hermes LLM Fallback
  { id: 'e_pol_luna',   from: 'policy',          to: 'luna',            path: 'M 735 230 L 735 292', kind: 'llm' },
];

const STATUS_STYLE = {
  ok:      { stroke: '#34d399', badgeBg: 'rgba(52, 211, 153, 0.16)',  badgeText: '#34d399', glow: 'rgba(52,211,153,0.28)' },
  warn:    { stroke: '#fbbf24', badgeBg: 'rgba(251, 191, 36, 0.16)',  badgeText: '#fbbf24', glow: 'rgba(251,191,36,0.32)' },
  blocked: { stroke: '#fb7185', badgeBg: 'rgba(251, 113, 133, 0.18)', badgeText: '#fb7185', glow: 'rgba(251,113,133,0.35)' },
  llm:     { stroke: '#c084fc', badgeBg: 'rgba(192, 132, 252, 0.18)', badgeText: '#c084fc', glow: 'rgba(192,132,252,0.35)' },
  error:   { stroke: '#f43f5e', badgeBg: 'rgba(244, 63, 94, 0.18)',   badgeText: '#fb7185', glow: 'rgba(244,63,94,0.35)' },
  skipped: { stroke: 'rgba(255,255,255,0.11)', badgeBg: 'rgba(255,255,255,0.05)', badgeText: '#71717a', glow: 'none' },
  idle:    { stroke: 'rgba(255,255,255,0.09)', badgeBg: 'rgba(255,255,255,0.04)', badgeText: '#52525b', glow: 'none' },
};

function el(tag, attrs = {}, text = null) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v !== null && v !== undefined) node.setAttribute(k, String(v));
  }
  if (text !== null) node.textContent = text;
  return node;
}

export class PipelineGraph {
  constructor(svgEl, onSelectStage) {
    this.svg = svgEl;
    this.onSelectStage = onSelectStage;
    this.stagesById = {};
    this.activeSequence = [];
    this.selectedId = 'ingress';
    this.playingIndex = -1;
    this.playTimer = null;
    this.edgeElements = {};
    this.nodeElements = {};
    this.packetEl = null;
    this._buildBase();
  }

  _buildBase() {
    this.svg.innerHTML = '';
    const defs = el('defs');

    // Glow filter for traveling packet
    const filter = el('filter', { id: 'packetGlow', x: '-50%', y: '-50%', width: '200%', height: '200%' });
    filter.appendChild(el('feGaussianBlur', { stdDeviation: '3.2', result: 'blur' }));
    const merge = el('feMerge');
    merge.appendChild(el('feMergeNode', { in: 'blur' }));
    merge.appendChild(el('feMergeNode', { in: 'SourceGraphic' }));
    filter.appendChild(merge);
    defs.appendChild(filter);

    // Arrowheads
    for (const [name, color] of [
      ['arrow-muted', 'rgba(255,255,255,0.22)'],
      ['arrow-ok', '#34d399'],
      ['arrow-cyan', '#38bdf8'],
      ['arrow-warn', '#fbbf24'],
      ['arrow-rose', '#fb7185'],
      ['arrow-llm', '#c084fc'],
    ]) {
      const marker = el('marker', {
        id: name, viewBox: '0 0 10 10', refX: '8', refY: '5',
        markerWidth: '5.5', markerHeight: '5.5', orient: 'auto-start-reverse',
      });
      marker.appendChild(el('path', { d: 'M 0 1.5 L 9 5 L 0 8.5 z', fill: color }));
      defs.appendChild(marker);
    }
    this.svg.appendChild(defs);

    // Subtle Lane Labels
    this.svg.appendChild(el('text', { x: 24, y: 20, fill: '#52525b', 'font-size': '9.5', 'font-family': 'JetBrains Mono', 'letter-spacing': '0.08em' }, 'PRIMARY DETERMINISTIC PIPELINE (SINGLE JEV REQUEST)'));
    this.svg.appendChild(el('text', { x: 84, y: 277, fill: '#52525b', 'font-size': '9.5', 'font-family': 'JetBrains Mono', 'letter-spacing': '0.08em' }, 'CONDITIONAL BRANCHES (READ-ONLY · SESSION LOOP · LLM FALLBACK)'));

    // Edge Layer
    const edgeGroup = el('g', { id: 'edges-layer' });
    for (const edge of GRAPH_EDGES) {
      const p = el('path', {
        id: edge.id,
        d: edge.path,
        class: 'pipe-edge',
        stroke: 'rgba(255,255,255,0.12)',
        'stroke-width': '1.6',
        'marker-end': 'url(#arrow-muted)',
      });
      edgeGroup.appendChild(p);
      this.edgeElements[edge.id] = p;
    }
    this.svg.appendChild(edgeGroup);

    // Node Layer
    const nodeGroup = el('g', { id: 'nodes-layer' });
    for (const n of GRAPH_NODES) {
      const g = el('g', { class: 'pipe-node', 'data-node': n.id, transform: `translate(${n.x}, ${n.y})` });
      const rect = el('rect', {
        class: 'node-box',
        x: 0, y: 0, width: n.w, height: n.h, rx: 11,
        fill: '#0d0d13',
        stroke: 'rgba(255,255,255,0.12)',
        'stroke-width': 1.2,
      });
      const stepPill = el('rect', { class: 'step-bg', x: 10, y: 10, width: 28, height: 17, rx: 4, fill: 'rgba(255,255,255,0.06)' });
      const stepText = el('text', { class: 'step-txt', x: 24, y: 22, 'text-anchor': 'middle', fill: '#a1a1aa', 'font-size': '9.5', 'font-family': 'JetBrains Mono', 'font-weight': '600' }, '');
      const statusPill = el('rect', { class: 'status-bg', x: n.w - 64, y: 10, width: 54, height: 17, rx: 8.5, fill: 'rgba(255,255,255,0.05)' });
      const statusText = el('text', { class: 'status-txt', x: n.w - 37, y: 21.5, 'text-anchor': 'middle', fill: '#71717a', 'font-size': '8.8', 'font-family': 'JetBrains Mono', 'font-weight': '600' }, 'IDLE');

      const titleText = el('text', { class: 'title-txt', x: 11, y: 46, fill: '#fafafa', 'font-size': '12.2', 'font-weight': '600' }, n.id);
      const metricText = el('text', { class: 'metric-txt', x: 11, y: 63, fill: '#a1a1aa', 'font-size': '10.2', 'font-family': 'JetBrains Mono' }, '—');

      g.append(rect, stepPill, stepText, statusPill, statusText, titleText, metricText);
      g.addEventListener('click', () => {
        this.stopPlayback();
        this.selectNode(n.id);
      });
      nodeGroup.appendChild(g);
      this.nodeElements[n.id] = g;
    }
    this.svg.appendChild(nodeGroup);

    // Animated Signal Packet (Antigravity light orb)
    this.packetEl = el('circle', {
      r: '5.5',
      fill: '#38bdf8',
      filter: 'url(#packetGlow)',
      opacity: '0',
      cx: '0',
      cy: '0',
    });
    this.svg.appendChild(this.packetEl);
  }

  computeActiveSequence(trace) {
    const stages = trace.stages || [];
    const byId = Object.fromEntries(stages.map((s) => [s.id, s]));
    const preBlocked = byId.extract_pregate?.status === 'blocked';
    if (preBlocked) {
      return [
        { node: 'ingress', edge: null },
        { node: 'extract_pregate', edge: 'e_in_ex' },
        { node: 'safety_guard', edge: 'e_pre_block' },
        { node: 'execute_iot', edge: 'e_guard_exec' },
      ];
    }
    const seq = [
      { node: 'ingress', edge: null },
      { node: 'extract_pregate', edge: 'e_in_ex' },
      { node: 'request_builder', edge: 'e_ex_rb' },
      { node: 'jev', edge: 'e_rb_jev' },
      { node: 'policy', edge: 'e_jev_pol' },
    ];
    if (byId.luna?.status === 'llm') {
      seq.push({ node: 'luna', edge: 'e_pol_luna' });
    } else if (byId.pending_slot?.status === 'warn') {
      seq.push({ node: 'pending_slot', edge: 'e_pol_pend' });
    } else if (byId.read_service?.status === 'ok') {
      seq.push({ node: 'read_service', edge: 'e_pol_read' });
      seq.push({ node: 'execute_iot', edge: 'e_read_exec' });
    } else {
      seq.push({ node: 'safety_guard', edge: 'e_pol_guard' });
      seq.push({ node: 'execute_iot', edge: 'e_guard_exec' });
    }
    return seq;
  }

  renderTrace(trace, { guided = true } = {}) {
    this.stopPlayback();
    this.stagesById = Object.fromEntries((trace.stages || []).map((s) => [s.id, s]));
    this.activeSequence = this.computeActiveSequence(trace);

    const outcome = trace.result?.outcome || 'executed';
    const flowColor =
      outcome === 'refused' || outcome === 'error' ? '#fb7185'
      : outcome === 'clarify' ? '#fbbf24'
      : this.stagesById.luna?.status === 'llm' ? '#c084fc'
      : '#38bdf8';
    const arrowId =
      outcome === 'refused' || outcome === 'error' ? 'arrow-rose'
      : outcome === 'clarify' ? 'arrow-warn'
      : this.stagesById.luna?.status === 'llm' ? 'arrow-llm'
      : 'arrow-cyan';

    // Reset all edges
    const activeEdgeIds = new Set(this.activeSequence.map((s) => s.edge).filter(Boolean));
    for (const edge of GRAPH_EDGES) {
      const p = this.edgeElements[edge.id];
      if (activeEdgeIds.has(edge.id)) {
        p.setAttribute('stroke', flowColor);
        p.setAttribute('stroke-width', '2.3');
        p.setAttribute('marker-end', `url(#${arrowId})`);
        p.classList.add('active-flow');
        p.style.opacity = '1';
      } else {
        p.setAttribute('stroke', 'rgba(255,255,255,0.10)');
        p.setAttribute('stroke-width', '1.3');
        p.setAttribute('marker-end', 'url(#arrow-muted)');
        p.classList.remove('active-flow');
        p.style.opacity = '0.55';
      }
    }

    // Update all nodes
    const activeNodeIds = new Set(this.activeSequence.map((s) => s.node));
    for (const n of GRAPH_NODES) {
      const st = this.stagesById[n.id];
      const g = this.nodeElements[n.id];
      if (!st || !g) continue;
      const style = STATUS_STYLE[st.status] || STATUS_STYLE.idle;
      const box = g.querySelector('.node-box');
      const stepTxt = g.querySelector('.step-txt');
      const statusBg = g.querySelector('.status-bg');
      const statusTxt = g.querySelector('.status-txt');
      const titleTxt = g.querySelector('.title-txt');
      const metricTxt = g.querySelector('.metric-txt');

      box.setAttribute('stroke', style.stroke);
      box.setAttribute('fill', activeNodeIds.has(n.id) ? '#101119' : '#0a0a0f');
      stepTxt.textContent = st.step;
      statusBg.setAttribute('fill', style.badgeBg);
      statusTxt.setAttribute('fill', style.badgeText);
      statusTxt.textContent = st.status.toUpperCase();
      titleTxt.textContent = st.label;
      const met = String(st.metric || '—');
      metricTxt.textContent = met.length > 24 ? met.slice(0, 23) + '…' : met;
      g.style.opacity = activeNodeIds.has(n.id) ? '1' : '0.46';
    }

    this.packetEl.setAttribute('fill', flowColor);
    if (guided) {
      this.playSequence();
    } else {
      const last = this.activeSequence[this.activeSequence.length - 1];
      this.playingIndex = this.activeSequence.length - 1;
      this.selectNode(last ? last.node : 'ingress');
    }
  }

  selectNode(nodeId) {
    this.selectedId = nodeId;
    for (const [id, g] of Object.entries(this.nodeElements)) {
      g.classList.toggle('selected', id === nodeId);
    }
    if (this.onSelectStage) {
      this.onSelectStage(nodeId);
    }
  }

  stopPlayback() {
    if (this.playTimer) {
      clearTimeout(this.playTimer);
      this.playTimer = null;
    }
    for (const g of Object.values(this.nodeElements)) {
      g.classList.remove('playing');
    }
    if (this.packetEl) this.packetEl.setAttribute('opacity', '0');
  }

  _animatePacketOnEdge(edgeId, durationMs = 340) {
    const pathEl = this.edgeElements[edgeId];
    if (!pathEl || !this.packetEl) return;
    const total = pathEl.getTotalLength();
    const t0 = performance.now();
    this.packetEl.setAttribute('opacity', '1');
    const tick = (now) => {
      const u = Math.min(1, (now - t0) / durationMs);
      const pt = pathEl.getPointAtLength(u * total);
      this.packetEl.setAttribute('cx', pt.x.toFixed(1));
      this.packetEl.setAttribute('cy', pt.y.toFixed(1));
      if (u < 1) {
        requestAnimationFrame(tick);
      } else {
        this.packetEl.setAttribute('opacity', '0');
      }
    };
    requestAnimationFrame(tick);
  }

  playSequence(stepDelayMs = 460) {
    this.stopPlayback();
    if (!this.activeSequence.length) return;
    this.playingIndex = 0;

    const advance = () => {
      const item = this.activeSequence[this.playingIndex];
      if (!item) {
        this.stopPlayback();
        return;
      }
      for (const [id, g] of Object.entries(this.nodeElements)) {
        g.classList.toggle('playing', id === item.node);
      }
      if (item.edge) {
        this._animatePacketOnEdge(item.edge, Math.min(340, stepDelayMs - 80));
      }
      this.selectNode(item.node);
      if (this.playingIndex < this.activeSequence.length - 1) {
        this.playingIndex += 1;
        this.playTimer = setTimeout(advance, stepDelayMs);
      } else {
        this.playTimer = setTimeout(() => {
          for (const g of Object.values(this.nodeElements)) g.classList.remove('playing');
        }, 550);
      }
    };
    advance();
  }

  step(delta) {
    this.stopPlayback();
    if (!this.activeSequence.length) return;
    const idx = Math.max(0, Math.min(this.activeSequence.length - 1, this.playingIndex + delta));
    this.playingIndex = idx;
    const item = this.activeSequence[idx];
    if (delta > 0 && item.edge) {
      this._animatePacketOnEdge(item.edge, 280);
    }
    this.selectNode(item.node);
  }
}
