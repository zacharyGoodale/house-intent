/* Prototype 3: Monolith — 4 Abstract 3D Home IoT Network Visualizations (Mesh, Rings, Matrix, Field) */
(() => {
  'use strict';

  const engine = window.HouseIntentEngine;
  const canvas = document.getElementById('mono-canvas');
  const ctx = canvas.getContext('2d');
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  const form = document.getElementById('mn-form');
  const input = document.getElementById('mn-input');
  const statusEl = document.getElementById('mn-status');
  const outputEl = document.getElementById('mn-output');
  const confirmEl = document.getElementById('mn-confirm');
  const yesBtn = document.getElementById('mn-yes');
  const noBtn = document.getElementById('mn-no');

  const VALID_SCENES = ['mesh', 'rings', 'matrix', 'field'];
  let scene = VALID_SCENES.includes(window.location.hash.slice(1))
    ? window.location.hash.slice(1)
    : 'mesh';

  let currentArea = 'living_room';
  let currentRes = null;
  let mode = 'executed'; // executed | blocked | confirm | read | llm
  let rotY = 0.2;
  let rotX = 0.36;
  let targetRotX = 0.36;
  let targetTiltY = 0;
  let t = 0;
  let burst = 0;

  /* ========================================================================
     Shared 3D Projection & Accent Helpers
     ======================================================================== */
  function project(x, y, z, cx, cy, scale, fov, cosY, sinY, cosX, sinX) {
    const px = x * scale;
    const py = y * scale;
    const pz = z * scale;
    const x1 = px * cosY - pz * sinY;
    const z1 = px * sinY + pz * cosY;
    const y2 = py * cosX - z1 * sinX;
    const z2 = py * sinX + z1 * cosX;
    const s = fov / (fov + z2 + scale * 2.15);
    return { x: cx + x1 * s, y: cy + y2 * s, z: z2, s };
  }

  function activeAccent() {
    const isWarm = currentRes && currentRes.visual && currentRes.visual.kelvin && currentRes.visual.kelvin <= 3000;
    if (mode === 'blocked') return [251, 113, 133];
    if (mode === 'confirm') return [251, 191, 36];
    if (mode === 'read') return [56, 189, 248];
    if (mode === 'llm') return [165, 180, 252];
    if (isWarm) return [251, 186, 116];
    return [240, 244, 252];
  }

  function drawEdge(a, b, stroke, lw = 0.75) {
    ctx.strokeStyle = stroke;
    ctx.lineWidth = lw;
    ctx.beginPath();
    ctx.moveTo(a.x, a.y);
    ctx.lineTo(b.x, b.y);
    ctx.stroke();
  }

  function drawNode(p, fill, r = 2) {
    ctx.fillStyle = fill;
    ctx.beginPath();
    ctx.arc(p.x, p.y, Math.max(0.7, r * p.s), 0, Math.PI * 2);
    ctx.fill();
  }

  function drawHalo(p, rgb, radius, alpha) {
    const rr = Math.max(2, radius * p.s);
    const g = ctx.createRadialGradient(p.x, p.y, 0.5, p.x, p.y, rr);
    g.addColorStop(0, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},${alpha})`);
    g.addColorStop(1, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},0)`);
    ctx.fillStyle = g;
    ctx.beginPath();
    ctx.arc(p.x, p.y, rr, 0, Math.PI * 2);
    ctx.fill();
  }

  // Deterministic pseudo-random helper so node clouds never jitter on reload
  function mulberry(seed) {
    let a = seed;
    return () => {
      a |= 0;
      a = (a + 0x6d2b79f5) | 0;
      let r = Math.imul(a ^ (a >>> 15), 1 | a);
      r = (r + Math.imul(r ^ (r >>> 7), 61 | r)) ^ r;
      return ((r ^ (r >>> 14)) >>> 0) / 4294967296;
    };
  }

  /* ========================================================================
     1. MESH — 3D Clustered Home IoT Mesh Topology (Zigbee / Thread aesthetic)
     ======================================================================== */
  const meshNodes = [];
  const meshLinks = [];
  (() => {
    const rand = mulberry(448);
    // Index 0: Central Coordinator Hub (house-intent)
    meshNodes.push({ x: 0, y: 0, z: 0, cluster: 'hub', kind: 'hub' });

    // Cluster centers arranged cleanly in 3D space
    const clusters = [
      { id: 'living_room', cx: -0.78, cy:  0.14, cz:  0.46, count: 11, spread: 0.42 },
      { id: 'bedroom',     cx: -0.34, cy: -0.36, cz: -0.76, count: 8,  spread: 0.36 },
      { id: 'kitchen',     cx:  0.76, cy:  0.04, cz: -0.36, count: 7,  spread: 0.34 },
      { id: 'entry',       cx:  0.68, cy:  0.24, cz:  0.68, count: 3,  spread: 0.22 },
      { id: 'cloud',       cx:  0.04, cy: -1.02, cz:  0.02, count: 1,  spread: 0.0  },
    ];

    clusters.forEach((c) => {
      const start = meshNodes.length;
      for (let i = 0; i < c.count; i++) {
        const th = rand() * Math.PI * 2;
        const ph = (rand() - 0.5) * Math.PI;
        const rad = i === 0 ? 0.04 : (0.35 + rand() * 0.65) * c.spread;
        meshNodes.push({
          x: c.cx + Math.cos(th) * Math.cos(ph) * rad,
          y: c.cy + Math.sin(ph) * rad * 0.65,
          z: c.cz + Math.sin(th) * Math.cos(ph) * rad,
          cluster: c.id,
          kind: i === 0 ? 'bridge' : 'device',
          phase: rand() * Math.PI * 2,
        });
      }
      // Hub -> cluster bridge link
      meshLinks.push({ a: 0, b: start, cluster: c.id, primary: true });

      // Intra-cluster mesh links
      for (let i = start; i < start + c.count; i++) {
        for (let j = i + 1; j < start + c.count; j++) {
          const d = Math.hypot(
            meshNodes[i].x - meshNodes[j].x,
            meshNodes[i].y - meshNodes[j].y,
            meshNodes[i].z - meshNodes[j].z
          );
          if (d < c.spread * 1.18 || i === start) {
            meshLinks.push({ a: i, b: j, cluster: c.id, primary: false });
          }
        }
      }
    });

    // Subtle ambient cross-cluster peer links (excluding isolated entry lock & cloud)
    const ambientPairs = [[1, 12], [12, 20], [2, 21]];
    ambientPairs.forEach(([a, b]) => {
      if (meshNodes[a] && meshNodes[b]) {
        meshLinks.push({ a, b, cluster: 'ambient', primary: false });
      }
    });
  })();

  function renderMesh(cx, cy, scale, fov, cosY, sinY, cosX, sinX) {
    const activeRoom = mode === 'llm' ? 'cloud' : ((currentRes && currentRes.room) || 'living_room');
    const rgb = activeAccent();

    // Project all mesh nodes with subtle organic float
    const pts = meshNodes.map((n) => {
      const drift = n.kind === 'hub' ? 0 : Math.sin(t * 0.9 + n.phase) * 0.018;
      return project(n.x, n.y + drift, n.z, cx, cy, scale, fov, cosY, sinY, cosX, sinX);
    });

    // Draw links
    meshLinks.forEach((lk, idx) => {
      const a = pts[lk.a];
      const b = pts[lk.b];
      const isTarget = lk.cluster === activeRoom;

      if (isTarget && mode === 'blocked' && lk.primary) {
        // Packet terminates halfway at a crimson firewall barrier before reaching entry cluster
        const mx = a.x + (b.x - a.x) * 0.46;
        const my = a.y + (b.y - a.y) * 0.46;
        drawEdge(a, { x: mx, y: my }, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},0.75)`, 1.25);
        drawEdge({ x: mx, y: my }, b, 'rgba(255,255,255,0.05)', 0.65);

        // Perpendicular firewall cut line
        const dx = b.x - a.x, dy = b.y - a.y;
        const len = Math.max(1, Math.hypot(dx, dy));
        const nx = (-dy / len) * 26;
        const ny = (dx / len) * 26;
        drawEdge({ x: mx - nx, y: my - ny }, { x: mx + nx, y: my + ny }, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},0.9)`, 1.5);
        drawHalo({ x: mx, y: my, s: 1 }, rgb, 22 + burst * 16, 0.5);
        return;
      }

      if (isTarget && mode !== 'blocked') {
        const alpha = lk.primary ? 0.62 : 0.34;
        drawEdge(a, b, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},${alpha})`, lk.primary ? 1.25 : 0.85);

        // Traveling signal packet along active links
        const speed = mode === 'confirm' ? 0.55 : 0.85;
        const rawP = (t * speed + idx * 0.19) % 1;
        const p = mode === 'confirm' ? (rawP < 0.5 ? rawP * 2 : (1 - rawP) * 2) : rawP;
        const px = a.x + (b.x - a.x) * p;
        const py = a.y + (b.y - a.y) * p;
        drawNode({ x: px, y: py, s: 1 }, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},0.95)`, 2.1);
      } else {
        const depth = (a.z + b.z) * 0.5;
        const alpha = Math.max(0.03, Math.min(0.14, 0.09 - (depth / (scale * 3)) * 0.06));
        drawEdge(a, b, `rgba(220,224,235,${alpha.toFixed(3)})`, 0.65);
      }
    });

    // Draw nodes
    meshNodes.forEach((n, i) => {
      const p = pts[i];
      if (n.kind === 'hub') {
        drawHalo(p, rgb, 26 + burst * 18, 0.35);
        drawNode(p, '#ffffff', 3.4);
        ctx.strokeStyle = 'rgba(255,255,255,0.32)';
        ctx.lineWidth = 0.85;
        ctx.beginPath();
        ctx.arc(p.x, p.y, 11 * p.s, 0, Math.PI * 2);
        ctx.stroke();
        return;
      }

      const isTarget = n.cluster === activeRoom;
      if (isTarget && mode !== 'blocked') {
        drawHalo(p, rgb, (n.kind === 'bridge' ? 18 : 12) + burst * 8, 0.55);
        drawNode(p, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},0.95)`, n.kind === 'bridge' ? 3.1 : 2.3);
      } else if (isTarget && mode === 'blocked') {
        drawNode(p, 'rgba(251,113,133,0.32)', 2.0);
      } else {
        const alpha = Math.max(0.1, Math.min(0.45, 0.28 - p.z / (scale * 3.5)));
        drawNode(p, `rgba(220,224,235,${alpha.toFixed(3)})`, n.kind === 'bridge' ? 2.2 : 1.5);
      }
    });
  }

  /* ========================================================================
     2. RINGS — 3D Orbital Hub-and-Spoke Telemetry Topology
     ======================================================================== */
  const ringBridges = [
    { id: 'living_room', angle: 0.4,  leaves: 9 },
    { id: 'bedroom',     angle: 2.05, leaves: 6 },
    { id: 'kitchen',     angle: 3.7,  leaves: 5 },
    { id: 'entry',       angle: 5.2,  leaves: 2 },
  ];

  function renderRings(cx, cy, scale, fov, cosY, sinY, cosX, sinX) {
    const activeRoom = (currentRes && currentRes.room) || 'living_room';
    const rgb = activeAccent();
    const rGate = 0.42;
    const rBridge = 0.78;
    const rLeaf = 1.18;
    const hub = project(0, 0, 0, cx, cy, scale, fov, cosY, sinY, cosX, sinX);

    // Draw 3 concentric orbital rings
    [
      { r: rGate,   col: mode === 'blocked' ? 'rgba(251,113,133,0.68)' : mode === 'confirm' ? 'rgba(251,191,36,0.52)' : 'rgba(255,255,255,0.22)', lw: mode === 'blocked' ? 1.35 : 0.8 },
      { r: rBridge, col: 'rgba(255,255,255,0.1)', lw: 0.7 },
      { r: rLeaf,   col: 'rgba(255,255,255,0.06)', lw: 0.65 },
    ].forEach((ring) => {
      ctx.strokeStyle = ring.col;
      ctx.lineWidth = ring.lw;
      ctx.beginPath();
      for (let k = 0; k <= 72; k++) {
        const ang = (k / 72) * Math.PI * 2;
        const p = project(Math.cos(ang) * ring.r, 0, Math.sin(ang) * ring.r, cx, cy, scale, fov, cosY, sinY, cosX, sinX);
        if (k === 0) ctx.moveTo(p.x, p.y);
        else ctx.lineTo(p.x, p.y);
      }
      ctx.stroke();
    });

    // If open-ended LLM question, draw clean vertical orbital column above hub
    if (mode === 'llm') {
      const top = project(0, -0.92, 0, cx, cy, scale, fov, cosY, sinY, cosX, sinX);
      drawEdge(hub, top, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},0.65)`, 1.1);
      drawHalo(top, rgb, 24 + burst * 12, 0.55);
      drawNode(top, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},0.95)`, 3.2);
    }

    // Spokes, room bridges, and outer IoT leaf endpoints
    ringBridges.forEach((br) => {
      const isActive = br.id === activeRoom && mode !== 'llm';
      const gatePt = project(Math.cos(br.angle) * rGate, 0, Math.sin(br.angle) * rGate, cx, cy, scale, fov, cosY, sinY, cosX, sinX);
      const brPt = project(Math.cos(br.angle) * rBridge, 0, Math.sin(br.angle) * rBridge, cx, cy, scale, fov, cosY, sinY, cosX, sinX);

      // Hub -> Gate -> Bridge spoke
      if (isActive && mode === 'blocked') {
        drawEdge(hub, gatePt, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},0.85)`, 1.35);
        drawEdge(gatePt, brPt, 'rgba(255,255,255,0.05)', 0.65);
        drawHalo(gatePt, rgb, 24 + burst * 16, 0.65);
        drawNode(gatePt, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},1)`, 3.0);
      } else if (isActive) {
        drawEdge(hub, brPt, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},0.55)`, 1.15);
        const prog = (t * 0.9) % 1;
        const px = hub.x + (brPt.x - hub.x) * prog;
        const py = hub.y + (brPt.y - hub.y) * prog;
        drawNode({ x: px, y: py, s: 1 }, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},0.95)`, 2.2);
        drawHalo(brPt, rgb, 16 + burst * 8, 0.55);
        drawNode(brPt, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},0.95)`, 3.0);
      } else {
        drawEdge(hub, brPt, 'rgba(255,255,255,0.08)', 0.65);
        drawNode(brPt, 'rgba(255,255,255,0.28)', 2.1);
      }

      // Leaf IoT device nodes fanning out from each room bridge
      const arcSpan = 0.72;
      for (let i = 0; i < br.leaves; i++) {
        const frac = br.leaves === 1 ? 0 : (i / (br.leaves - 1)) - 0.5;
        const ang = br.angle + frac * arcSpan;
        const elev = Math.sin(i * 1.7 + br.angle) * 0.14;
        const leaf = project(Math.cos(ang) * rLeaf, elev, Math.sin(ang) * rLeaf, cx, cy, scale, fov, cosY, sinY, cosX, sinX);

        if (isActive && mode !== 'blocked') {
          drawEdge(brPt, leaf, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},0.32)`, 0.85);
          drawHalo(leaf, rgb, 10 + burst * 6, 0.48);
          drawNode(leaf, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},0.92)`, 2.2);
        } else {
          drawEdge(brPt, leaf, 'rgba(255,255,255,0.045)', 0.6);
          drawNode(leaf, 'rgba(255,255,255,0.18)', 1.5);
        }
      }
    });

    // Hub Core
    drawHalo(hub, rgb, 24 + burst * 14, 0.35);
    drawNode(hub, '#ffffff', 3.4);
  }

  /* ========================================================================
     3. MATRIX — 3-Plane 3D Signal -> Guard -> IoT Device Lattice
     ======================================================================== */
  const matrixInput = [];
  const matrixGuard = [];
  const matrixDevices = [];
  (() => {
    // Plane 1 (x = -1.05): 5 acoustic input nodes
    for (let i = 0; i < 5; i++) {
      matrixInput.push({ x: -1.05, y: (i - 2) * 0.24, z: 0 });
    }
    // Plane 2 (x = 0): 4x4 Jev + Safety Guard lattice
    for (let r = 0; r < 4; r++) {
      for (let c = 0; c < 4; c++) {
        matrixGuard.push({ x: 0, y: (r - 1.5) * 0.28, z: (c - 1.5) * 0.28 });
      }
    }
    // Plane 3 (x = +1.05): 4x5 Home Assistant entity endpoints tagged by room
    const roomMap = ['living_room', 'living_room', 'bedroom', 'kitchen', 'entry'];
    for (let r = 0; r < 4; r++) {
      for (let c = 0; c < 5; c++) {
        matrixDevices.push({
          x: 1.05,
          y: (r - 1.5) * 0.26,
          z: (c - 2) * 0.24,
          room: roomMap[c],
        });
      }
    }
  })();

  function renderMatrix(cx, cy, scale, fov, cosY, sinY, cosX, sinX) {
    const activeRoom = (currentRes && currentRes.room) || 'living_room';
    const rgb = activeAccent();

    const pIn = matrixInput.map((n) => project(n.x, n.y, n.z, cx, cy, scale, fov, cosY, sinY, cosX, sinX));
    const pGd = matrixGuard.map((n) => project(n.x, n.y, n.z, cx, cy, scale, fov, cosY, sinY, cosX, sinX));
    const pDv = matrixDevices.map((n) => project(n.x, n.y, n.z, cx, cy, scale, fov, cosY, sinY, cosX, sinX));

    // Faint vertical frame outline on the Guard plane
    const gf = [[-0.52, -0.52], [0.52, -0.52], [0.52, 0.52], [-0.52, 0.52]]
      .map(([y, z]) => project(0, y, z, cx, cy, scale, fov, cosY, sinY, cosX, sinX));
    const guardStroke = mode === 'blocked' ? 'rgba(251,113,133,0.68)'
      : mode === 'confirm' ? 'rgba(251,191,36,0.52)'
        : 'rgba(255,255,255,0.14)';
    for (let i = 0; i < 4; i++) {
      drawEdge(gf[i], gf[(i + 1) % 4], guardStroke, mode === 'blocked' ? 1.3 : 0.8);
    }

    // Input -> Guard filaments
    pIn.forEach((a, i) => {
      const targetG = pGd[(i * 3 + 1) % pGd.length];
      drawEdge(a, targetG, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},${mode === 'blocked' ? 0.55 : 0.28})`, 0.9);
      const prog = (t * 0.9 + i * 0.17) % 1;
      drawNode({ x: a.x + (targetG.x - a.x) * prog, y: a.y + (targetG.y - a.y) * prog, s: 1 }, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},0.9)`, 1.9);
      drawNode(a, 'rgba(255,255,255,0.55)', 2.1);
    });

    // Guard lattice nodes
    pGd.forEach((g, idx) => {
      if (mode === 'blocked') {
        drawHalo(g, rgb, 10 + burst * 8, 0.35);
        drawNode(g, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},0.82)`, 2.0);
      } else {
        drawNode(g, idx % 3 === 1 ? 'rgba(255,255,255,0.58)' : 'rgba(255,255,255,0.18)', 1.7);
      }
    });

    // Guard -> Device Plane filaments (suppressed when blocked or routed to Luna)
    pDv.forEach((d, i) => {
      const dev = matrixDevices[i];
      const isTarget = dev.room === activeRoom && mode !== 'blocked' && mode !== 'llm';
      if (isTarget) {
        const src = pGd[(i * 5) % pGd.length];
        drawEdge(src, d, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},0.42)`, 0.95);
        const prog = (t * 0.85 + i * 0.13) % 1;
        drawNode({ x: src.x + (d.x - src.x) * prog, y: src.y + (d.y - src.y) * prog, s: 1 }, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},0.95)`, 2.0);
        drawHalo(d, rgb, 12 + burst * 8, 0.52);
        drawNode(d, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},0.95)`, 2.5);
      } else {
        drawNode(d, 'rgba(255,255,255,0.16)', 1.5);
      }
    });
  }

  /* ========================================================================
     4. FIELD — 3D Geodesic IoT Constellation with Internal Routing Chords
     ======================================================================== */
  const FIELD_N = 136;
  const fieldPts = [];
  const fieldEdges = [];
  (() => {
    const golden = Math.PI * (3 - Math.sqrt(5));
    for (let i = 0; i < FIELD_N; i++) {
      const y = 1 - (i / (FIELD_N - 1)) * 2;
      const r = Math.sqrt(Math.max(0, 1 - y * y));
      const th = golden * i;
      const x = Math.cos(th) * r;
      const z = Math.sin(th) * r;
      // Assign sectors on the sphere to real home zones
      const sector = x < -0.15 && z > 0 ? 'living_room'
        : x < -0.1 && z <= 0 ? 'bedroom'
          : x >= 0.25 && z < 0.1 ? 'kitchen'
            : x >= 0.35 && z >= 0.2 ? 'entry'
              : 'ambient';
      fieldPts.push({ x, y, z, sector, phase: i * 0.28 });
    }
    for (let i = 0; i < FIELD_N; i++) {
      for (let j = i + 1; j < FIELD_N; j++) {
        const d = Math.hypot(
          fieldPts[i].x - fieldPts[j].x,
          fieldPts[i].y - fieldPts[j].y,
          fieldPts[i].z - fieldPts[j].z
        );
        if (d < 0.43) fieldEdges.push([i, j]);
      }
    }
  })();

  function renderField(cx, cy, scale, fov, cosY, sinY, cosX, sinX) {
    const activeRoom = (currentRes && currentRes.room) || 'living_room';
    const rgb = activeAccent();
    const sScale = scale * 1.08;
    const center = project(0, 0, 0, cx, cy, sScale, fov, cosY, sinY, cosX, sinX);

    const pts = new Array(FIELD_N);
    for (let i = 0; i < FIELD_N; i++) {
      const p = fieldPts[i];
      let sc = 1 + burst * 0.09 * Math.sin(p.phase + rotY * 4);
      let px = p.x, py = p.y, pz = p.z;
      if (mode === 'blocked') {
        const norm = Math.abs(px) + Math.abs(py) + Math.abs(pz);
        sc *= 0.92 / Math.max(0.5, norm);
      } else if (mode === 'confirm') {
        py *= 0.48;
        sc *= 1.08;
      } else if (mode === 'llm') {
        sc *= 1.15;
      }
      pts[i] = project(px * sc, py * sc, pz * sc, cx, cy, sScale, fov, cosY, sinY, cosX, sinX);
    }

    // Geodesic surface wireframe
    for (let e = 0; e < fieldEdges.length; e++) {
      const i = fieldEdges[e][0], j = fieldEdges[e][1];
      const a = pts[i], b = pts[j];
      const activeSector = fieldPts[i].sector === activeRoom && fieldPts[j].sector === activeRoom && mode !== 'llm';
      if (activeSector) {
        drawEdge(a, b, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},${mode === 'blocked' ? 0.42 : 0.34})`, 0.9);
      } else {
        const depth = (a.z + b.z) * 0.5;
        const alpha = Math.max(0.015, Math.min(0.16, 0.09 - (depth / (sScale * 2.2)) * 0.09));
        drawEdge(a, b, `rgba(220,224,235,${alpha.toFixed(3)})`, 0.65);
      }
    }

    // Internal routing chords from central hub -> active sector nodes
    drawHalo(center, rgb, 18 + burst * 10, 0.35);
    drawNode(center, '#ffffff', 2.6);

    for (let i = 0; i < FIELD_N; i++) {
      const pt = pts[i];
      const isSector = fieldPts[i].sector === activeRoom && mode !== 'llm';
      if (isSector && i % 3 === 0) {
        if (mode === 'blocked') {
          const mx = center.x + (pt.x - center.x) * 0.45;
          const my = center.y + (pt.y - center.y) * 0.45;
          drawEdge(center, { x: mx, y: my }, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},0.45)`, 0.85);
          drawNode({ x: mx, y: my, s: 1 }, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},0.9)`, 1.8);
        } else {
          drawEdge(center, pt, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},0.22)`, 0.75);
          const prog = (t * 0.8 + i * 0.11) % 1;
          drawNode({ x: center.x + (pt.x - center.x) * prog, y: center.y + (pt.y - center.y) * prog, s: 1 }, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},0.9)`, 1.7);
        }
      }

      if (isSector && mode !== 'blocked') {
        drawHalo(pt, rgb, 9 + burst * 5, 0.45);
        drawNode(pt, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},0.92)`, 2.1);
      } else {
        const alpha = Math.max(0.05, Math.min(0.5, 0.3 - pt.z / (sScale * 2.4)));
        drawNode(pt, `rgba(225,228,236,${alpha.toFixed(3)})`, 1.4);
      }
    }
  }

  /* ========================================================================
     Main Render Loop & Controls
     ======================================================================== */
  function resize() {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.floor(window.innerWidth * dpr);
    canvas.height = Math.floor(window.innerHeight * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  function render() {
    const w = window.innerWidth;
    const h = window.innerHeight;
    ctx.clearRect(0, 0, w, h);

    const cx = w * 0.5;
    const cy = h * 0.46;
    const scale = Math.min(w, h) * 0.32;
    const fov = 620;

    rotX += (targetRotX - rotX) * 0.04;
    const ry = rotY + targetTiltY;
    const cosY = Math.cos(ry), sinY = Math.sin(ry);
    const cosX = Math.cos(rotX), sinX = Math.sin(rotX);

    if (scene === 'mesh') renderMesh(cx, cy, scale, fov, cosY, sinY, cosX, sinX);
    else if (scene === 'rings') renderRings(cx, cy, scale, fov, cosY, sinY, cosX, sinX);
    else if (scene === 'matrix') renderMatrix(cx, cy, scale, fov, cosY, sinY, cosX, sinX);
    else renderField(cx, cy, scale, fov, cosY, sinY, cosX, sinX);

    burst *= 0.93;
    if (!reduced) {
      t += 0.016;
      rotY += scene === 'matrix' ? 0.0012 : 0.0024;
      requestAnimationFrame(render);
    }
  }

  function setScene(nextScene) {
    if (!VALID_SCENES.includes(nextScene)) return;
    scene = nextScene;
    burst = 0.85;
    if (scene === 'matrix') {
      rotY = -0.22;
      targetRotX = 0.16;
    } else if (scene === 'rings') {
      targetRotX = 0.62;
    } else {
      targetRotX = 0.32;
    }
    document.querySelectorAll('.m-mode').forEach((btn) => {
      const on = btn.dataset.scene === scene;
      btn.classList.toggle('active', on);
      btn.setAttribute('aria-selected', String(on));
    });
    if (history.replaceState) history.replaceState(null, '', `#${scene}`);
    if (reduced) render();
  }

  document.querySelectorAll('.m-mode').forEach((btn) => {
    btn.addEventListener('click', () => setScene(btn.dataset.scene));
  });

  window.addEventListener('keydown', (e) => {
    const tag = (e.target && e.target.tagName) || '';
    if (tag === 'INPUT' || tag === 'TEXTAREA' || e.metaKey || e.ctrlKey || e.altKey) return;
    const idx = Number(e.key) - 1;
    if (idx >= 0 && idx < VALID_SCENES.length) setScene(VALID_SCENES[idx]);
  });

  window.addEventListener('pointermove', (e) => {
    if (reduced) return;
    const baseTiltX = scene === 'rings' ? 0.62 : scene === 'matrix' ? 0.16 : 0.32;
    targetTiltY = (e.clientX / window.innerWidth - 0.5) * 0.45;
    targetRotX = baseTiltX + (e.clientY / window.innerHeight - 0.5) * 0.25;
  }, { passive: true });

  function applyResult(res, withChime = false) {
    currentRes = res;
    mode = res.kind;
    burst = 1;
    statusEl.dataset.kind = res.kind;

    if (res.kind === 'blocked') {
      outputEl.textContent = 'refused · Layer 1 pre-gate (0 Jev calls)';
    } else if (res.needsConfirm) {
      outputEl.textContent = 'confirm · switch.demo_coffee_maker (p=0.81 < 0.85)';
    } else if (res.calls && res.calls.length) {
      const c = res.calls[0];
      outputEl.textContent = `${c.domain}.${c.service} · ${c.entity_ids.length} ${c.entity_ids.length === 1 ? 'entity' : 'entities'} · p=${res.confidence.toFixed(2)}`;
    } else {
      outputEl.textContent = res.reply;
    }

    confirmEl.classList.toggle('hidden', !res.needsConfirm);
    if (withChime) engine.playChime(res.kind);
    if (reduced) render();
  }

  form.addEventListener('submit', (e) => {
    e.preventDefault();
    applyResult(engine.evaluate(input.value, currentArea, 'riley'), true);
  });

  document.querySelectorAll('.m-ex').forEach((btn) => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.m-ex').forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      input.value = btn.dataset.cmd;
      currentArea = btn.dataset.area || 'living_room';
      applyResult(engine.evaluate(input.value, currentArea, 'riley'), true);
    });
  });

  yesBtn.addEventListener('click', () => {
    applyResult({
      kind: 'executed',
      confidence: 0.99,
      room: 'kitchen',
      reply: 'Turned on the coffee maker.',
      calls: [{ domain: 'switch', service: 'turn_on', entity_ids: ['switch.demo_coffee_maker'], data: {} }],
    }, true);
  });

  noBtn.addEventListener('click', () => {
    applyResult({
      kind: 'blocked',
      confidence: 0.98,
      room: 'kitchen',
      reply: 'Cancelled.',
      calls: [],
    }, true);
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
  setScene(scene);
  applyResult(engine.evaluate(input.value, currentArea, 'riley'), false);
  render();
})();
