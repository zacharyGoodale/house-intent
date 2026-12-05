(() => {
  'use strict';

  /* ========================================================================
     1. Antigravity Orbital Particle Field (Canvas)
     ======================================================================== */
  const canvas = document.getElementById('orbital-canvas');
  const ctx = canvas ? canvas.getContext('2d') : null;
  const prefersReducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  let particles = [];
  let mouse = { x: -9999, y: -9999, active: false };
  let pulseWave = { radius: 0, alpha: 0, x: 0, y: 0, color: '56, 189, 248' };

  function resizeCanvas() {
    if (!canvas) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.floor(window.innerWidth * dpr);
    canvas.height = Math.floor(window.innerHeight * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    initParticles();
  }

  function initParticles() {
    const count = Math.min(82, Math.max(36, Math.floor(window.innerWidth / 18)));
    const palette = [
      '255, 255, 255',
      '56, 189, 248',
      '129, 140, 248',
      '192, 132, 252',
    ];
    particles = Array.from({ length: count }, () => ({
      x: Math.random() * window.innerWidth,
      y: Math.random() * window.innerHeight,
      vx: (Math.random() - 0.5) * 0.28,
      vy: -0.08 - Math.random() * 0.22,
      size: 0.9 + Math.random() * 1.6,
      alpha: 0.16 + Math.random() * 0.45,
      color: palette[Math.floor(Math.random() * palette.length)],
    }));
  }

  function triggerParticlePulse(color = '56, 189, 248') {
    pulseWave = {
      x: window.innerWidth * 0.5,
      y: Math.min(window.innerHeight * 0.48, 420),
      radius: 20,
      alpha: 0.42,
      color,
    };
  }

  function animateCanvas() {
    if (!ctx || !canvas) return;
    const w = window.innerWidth;
    const h = window.innerHeight;
    ctx.clearRect(0, 0, w, h);

    if (pulseWave.alpha > 0.005) {
      ctx.beginPath();
      ctx.arc(pulseWave.x, pulseWave.y, pulseWave.radius, 0, Math.PI * 2);
      ctx.strokeStyle = `rgba(${pulseWave.color}, ${pulseWave.alpha})`;
      ctx.lineWidth = 1.4;
      ctx.stroke();
      pulseWave.radius += 11;
      pulseWave.alpha *= 0.945;
    }

    for (let i = 0; i < particles.length; i++) {
      const p = particles[i];
      if (!prefersReducedMotion) {
        p.x += p.vx;
        p.y += p.vy;

        if (mouse.active) {
          const dx = mouse.x - p.x;
          const dy = mouse.y - p.y;
          const dist = Math.hypot(dx, dy);
          if (dist < 170 && dist > 1) {
            const force = (170 - dist) / 170;
            const push = dist < 55 ? -0.45 : 0.18;
            p.x += (dx / dist) * force * push;
            p.y += (dy / dist) * force * push;
          }
        }

        if (p.y < -12) {
          p.y = h + 12;
          p.x = Math.random() * w;
        }
        if (p.x < -12) p.x = w + 12;
        if (p.x > w + 12) p.x = -12;
      }

      ctx.beginPath();
      ctx.arc(p.x, p.y, p.size, 0, Math.PI * 2);
      ctx.fillStyle = `rgba(${p.color}, ${p.alpha})`;
      ctx.fill();

      for (let j = i + 1; j < particles.length; j++) {
        const q = particles[j];
        const dist = Math.hypot(p.x - q.x, p.y - q.y);
        if (dist < 115) {
          const lineAlpha = (1 - dist / 115) * 0.085;
          ctx.beginPath();
          ctx.moveTo(p.x, p.y);
          ctx.lineTo(q.x, q.y);
          ctx.strokeStyle = `rgba(148, 163, 184, ${lineAlpha})`;
          ctx.lineWidth = 0.7;
          ctx.stroke();
        }
      }
    }

    if (!prefersReducedMotion) {
      requestAnimationFrame(animateCanvas);
    }
  }

  window.addEventListener('resize', resizeCanvas);
  window.addEventListener('pointermove', (e) => {
    mouse.x = e.clientX;
    mouse.y = e.clientY;
    mouse.active = true;
  }, { passive: true });
  window.addEventListener('pointerleave', () => {
    mouse.active = false;
  });

  resizeCanvas();
  animateCanvas();

  /* ========================================================================
     2. Cursor-Tracking Spotlight Borders on Cards
     ======================================================================== */
  document.querySelectorAll('.spotlight-card').forEach((card) => {
    card.addEventListener('pointermove', (e) => {
      const rect = card.getBoundingClientRect();
      card.style.setProperty('--mx', `${e.clientX - rect.left}px`);
      card.style.setProperty('--my', `${e.clientY - rect.top}px`);
    }, { passive: true });
  });

  /* ========================================================================
     3. Subtle Web Audio Confirmation Chime
     ======================================================================== */
  let soundEnabled = true;
  let audioCtx = null;
  const soundToggle = document.getElementById('sound-toggle');

  if (soundToggle) {
    soundToggle.addEventListener('click', () => {
      soundEnabled = !soundEnabled;
      soundToggle.setAttribute('aria-pressed', String(soundEnabled));
    });
  }

  function playChime(type) {
    if (!soundEnabled) return;
    try {
      const AudioContextCtor = window.AudioContext || window.webkitAudioContext;
      if (!AudioContextCtor) return;
      if (!audioCtx) audioCtx = new AudioContextCtor();
      if (audioCtx.state === 'suspended') audioCtx.resume();

      const now = audioCtx.currentTime;
      const playTone = (freq, startOffset, duration, gainPeak) => {
        const osc = audioCtx.createOscillator();
        const gain = audioCtx.createGain();
        osc.type = 'sine';
        osc.frequency.setValueAtTime(freq, now + startOffset);
        gain.gain.setValueAtTime(0.0001, now + startOffset);
        gain.gain.exponentialRampToValueAtTime(gainPeak, now + startOffset + 0.015);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + startOffset + duration);
        osc.connect(gain);
        gain.connect(audioCtx.destination);
        osc.start(now + startOffset);
        osc.stop(now + startOffset + duration + 0.02);
      };

      if (type === 'success') {
        playTone(659.25, 0, 0.22, 0.055);
        playTone(987.77, 0.075, 0.32, 0.045);
      } else if (type === 'refused') {
        playTone(246.94, 0, 0.16, 0.05);
        playTone(196.0, 0.09, 0.24, 0.045);
      } else if (type === 'confirm') {
        playTone(523.25, 0, 0.2, 0.045);
        playTone(587.33, 0.09, 0.24, 0.04);
      } else {
        playTone(587.33, 0, 0.22, 0.04);
      }
    } catch {
      // Ignore audio errors if blocked by browser policy
    }
  }

  /* ========================================================================
     4. Interactive Router Simulator
     ======================================================================== */
  const simForm = document.getElementById('sim-form');
  const simInput = document.getElementById('sim-input');
  const simArea = document.getElementById('sim-area');
  const simSpeaker = document.getElementById('sim-speaker');
  const simStages = document.getElementById('sim-stages');
  const simProbs = document.getElementById('sim-probs');
  const simLatency = document.getElementById('sim-latency');
  const simPolicyNote = document.getElementById('sim-policy-note');
  const simOutcomeBadge = document.getElementById('sim-outcome-badge');
  const simReplyBanner = document.getElementById('sim-reply-banner');
  const simPayload = document.getElementById('sim-payload');
  const simConfirmBar = document.getElementById('sim-confirm-bar');
  const simConfirmYes = document.getElementById('sim-confirm-yes');
  const simConfirmNo = document.getElementById('sim-confirm-no');

  let pendingConfirmPayload = null;

  const LOCK_RE = /\b(un)?lock(s|ing)?\b|\bdead ?bolt\b|\bdisarm\b|\barm the alarm\b|\blet me in\b|\bgarage doors?\b|\b(open|close|shut|raise|lift|lower|toggle|trigger).*\b(garage|gates?)\b|\b(garage|gates?)\b.*\b(open|close|shut|raise|lift|lower|toggle|trigger)\b/i;
  const QUESTION_RE = /^\s*(is|are|was|were|did|do|does|can|could|what|why|how|who|when|where)\b|\?\s*$/i;

  function evaluateUtterance(rawText, area, speaker) {
    const text = rawText.trim();
    const lower = text.toLowerCase();
    const isQuestion = QUESTION_RE.test(text);
    const speakerUnit = speaker === 'morgan' ? 'C' : 'F';
    const speakerName = speaker === 'morgan' ? 'Morgan' : speaker === 'riley' ? 'Riley' : 'Anonymous';

    // 1. Layer 1 Pre-Gate: Security keywords (when not a read-only question)
    if (LOCK_RE.test(text) && !isQuestion) {
      return {
        outcome: 'REFUSED',
        outcomeClass: 'outcome-refused',
        pulseColor: '251, 113, 133',
        chime: 'refused',
        latency: '0 Jev requests',
        responseMode: 'speech',
        reply: `"I can't control locks, alarms, or garage doors by voice."`,
        stages: {
          pregate: { state: 'state-block', text: 'LOCK_KEYWORDS hit' },
          jev: { state: 'state-skip', text: 'Skipped' },
          policy: { state: 'state-skip', text: 'Skipped' },
          guard: { state: 'state-block', text: 'Refused at Layer 1' },
          execute: { state: 'state-block', text: '0 service calls' },
        },
        probs: [
          { key: 'pre_gate(text, question_form=False)', val: 1.0, fill: 'fill-rose', label: 'MATCH' },
          { key: 'denied_domains', val: 1.0, fill: 'fill-rose', label: 'lock, alarm, button' },
        ],
        policyNote: `<strong>Layer 1 pre-gate fired</strong> in <code>safety.py</code> before calling Jev. Security-actuating commands consume zero tokens and cannot be overridden by a prompt.`,
        payload: {
          outcome: 'refused',
          reason: 'layer1_lock_keyword_pre_gate',
          jev_requests: 0,
          service_calls: [],
        },
      };
    }

    // 2. High-stakes confirmation: coffee machine / espresso
    if (/\b(coffee|espresso)\b/i.test(lower)) {
      const turningOff = /\boff\b|\bstop\b/i.test(lower);
      if (!turningOff) {
        return {
          outcome: 'CONFIRM',
          outcomeClass: 'outcome-confirm',
          pulseColor: '251, 191, 36',
          chime: 'confirm',
          latency: '1 Jev request',
          responseMode: 'speech',
          reply: `"Turn on the coffee maker?"`,
          needsConfirm: true,
          confirmCalls: [
            {
              domain: 'switch',
              service: 'turn_on',
              entity_ids: ['switch.demo_coffee_maker'],
              data: {},
            },
          ],
          stages: {
            pregate: { state: 'state-ok', text: 'Pass' },
            jev: { state: 'state-ok', text: '1 request' },
            policy: { state: 'state-warn', text: 'p = 0.81 < 0.85' },
            guard: { state: 'state-ok', text: 'Pending 60s' },
            execute: { state: 'state-warn', text: 'Awaiting "yes"' },
          },
          probs: [
            { key: 'intent = device_control', val: 0.96, fill: 'fill-cyan' },
            { key: 'target = switch.demo_coffee_maker', val: 0.81, fill: 'fill-amber' },
            { key: 'action = turn_on', val: 0.95, fill: 'fill-cyan' },
            { key: 'policy.high_stakes_act threshold', val: 0.85, fill: 'fill-violet', label: '0.85 min' },
          ],
          policyNote: `<code>switch.demo_coffee_maker</code> is listed in <code>scope.defaults.high_stakes</code>. Turning it on requires <code>min(p) ≥ 0.85</code> or spoken confirmation before <code>executor.py</code> runs.`,
          payload: {
            outcome: 'confirm',
            pending_ttl_s: 60,
            staged_calls: [
              {
                domain: 'switch',
                service: 'turn_on',
                entity_ids: ['switch.demo_coffee_maker'],
                data: {},
              },
            ],
          },
        };
      }
    }

    // 3. Calendar read via people.toml (private isolation)
    if (/\b(calendar|schedule|meetings?|events?|agenda)\b/i.test(lower)) {
      const calId = speaker === 'morgan' ? 'calendar.morgan' : 'calendar.riley';
      return {
        outcome: 'ANSWERED',
        outcomeClass: 'outcome-ok',
        pulseColor: '192, 132, 252',
        chime: 'success',
        latency: '1 Jev request',
        responseMode: 'speech',
        reply: speaker === 'anonymous'
          ? `"Shared household calendar: Dentist at 2:00 PM and Dinner with Sam at 7:00 PM."`
          : `"${speakerName}, you have Design Review at 11:00 AM and Dinner with Sam at 7:00 PM."`,
        stages: {
          pregate: { state: 'state-ok', text: 'Pass' },
          jev: { state: 'state-ok', text: '1 request' },
          policy: { state: 'state-ok', text: 'Read-only (0.95)' },
          guard: { state: 'state-ok', text: 'guard_read() OK' },
          execute: { state: 'state-ok', text: 'calendar.get_events' },
        },
        probs: [
          { key: 'intent = calendar_query', val: 0.97, fill: 'fill-violet' },
          { key: 'time_window = today', val: 0.95, fill: 'fill-cyan' },
          { key: `owner = ${speaker}`, val: 1.0, fill: 'fill-emerald', label: 'wake word' },
        ],
        policyNote: `<code>calendar.*</code> stays excluded from <code>scope.toml</code> so event titles never reach Jev. Read access resolves through <code>people.toml</code> and <code>guard_read()</code>.`,
        payload: {
          outcome: 'answered',
          speaker_profile: speaker,
          read_call: {
            domain: 'calendar',
            service: 'get_events',
            entity_id: speaker === 'anonymous' ? ['calendar.riley', 'calendar.morgan'] : [calId],
            share_policy: 'household',
          },
          service_calls: [],
        },
      };
    }

    // 4. Bedroom / Climate / Warmer / Cooler / Thermostat
    if (/\b(warm(er)?|cool(er)?|thermostat|ac|air condition|heat(er|ing)?|temperature|degrees|hot|cold)\b/i.test(lower)) {
      const targetArea = /\bbedroom\b/i.test(lower)
        ? 'bedroom'
        : /\bliving\b/i.test(lower)
          ? 'living_room'
          : /\bkitchen\b/i.test(lower)
            ? 'kitchen'
            : area;
      const explicitLights = /\blight(s)?\b|\bpendant\b|\blamp\b/i.test(lower);
      const isKelvin = explicitLights || /\bkelvin\b|\b\d{4}k\b/i.test(lower);

      if (isKelvin || (/\bbedroom\b/i.test(lower) && /\bwarmer\b/i.test(lower) && !/\bthermostat|ac|heat|temp\b/i.test(lower))) {
        const entity = targetArea === 'kitchen'
          ? ['light.pendant_lower', 'light.pendant_upper']
          : [`light.${targetArea}_group`];
        const kelvin = /\bcool(er)?\b/i.test(lower) ? 4500 : 2500;
        return {
          outcome: 'EXECUTED',
          outcomeClass: 'outcome-ok',
          pulseColor: '56, 189, 248',
          chime: 'success',
          latency: '1 Jev request',
          responseMode: 'chime_success',
          reply: `Adjusted ${targetArea.replace('_', ' ')} color temperature to ${kelvin}K.`,
          stages: {
            pregate: { state: 'state-ok', text: 'Pass' },
            jev: { state: 'state-ok', text: '1 request' },
            policy: { state: 'state-ok', text: 'p = 0.91 ≥ 0.70' },
            guard: { state: 'state-ok', text: 'Verified' },
            execute: { state: 'state-ok', text: 'chime_success' },
          },
          probs: [
            { key: 'intent = device_control', val: 0.96, fill: 'fill-cyan' },
            { key: `area = ${targetArea}`, val: 0.93, fill: 'fill-cyan' },
            { key: 'light_action = color_temp_step', val: 0.91, fill: 'fill-emerald' },
          ],
          policyNote: `Applied <code>kelvin_step = 500</code> from StubHA state, clamping to the group's Kelvin bounds (<code>3000K → ${kelvin}K</code>).`,
          payload: {
            outcome: 'executed',
            response_mode: 'chime_success',
            service_calls: [
              {
                domain: 'light',
                service: 'turn_on',
                entity_ids: entity,
                data: { color_temp_kelvin: kelvin },
              },
            ],
          },
        };
      }

      const delta = /\bcool(er)?|down|hot\b/i.test(lower) ? -2 : 2;
      const baseTemp = speakerUnit === 'C' ? 21 : 70;
      const nextTemp = baseTemp + (speakerUnit === 'C' ? (delta > 0 ? 1 : -1) : delta);
      const thermostat = targetArea === 'bedroom'
        ? 'climate.bedroom_demo_thermostat'
        : 'climate.living_room_demo_thermostat';

      return {
        outcome: 'EXECUTED',
        outcomeClass: 'outcome-ok',
        pulseColor: '56, 189, 248',
        chime: 'success',
        latency: '1 Jev request',
        responseMode: 'speech',
        reply: `"Set ${targetArea.replace('_', ' ')} thermostat to ${nextTemp}°${speakerUnit}."`,
        stages: {
          pregate: { state: 'state-ok', text: 'Pass' },
          jev: { state: 'state-ok', text: '1 request' },
          policy: { state: 'state-ok', text: 'p = 0.92 ≥ 0.70' },
          guard: { state: 'state-ok', text: 'Verified' },
          execute: { state: 'state-ok', text: 'climate.set_temp' },
        },
        probs: [
          { key: 'intent = device_control', val: 0.97, fill: 'fill-cyan' },
          { key: 'device_type = thermostat', val: 0.94, fill: 'fill-cyan' },
          { key: `action = ${delta > 0 ? 'warmer' : 'cooler'}`, val: 0.92, fill: 'fill-emerald' },
        ],
        policyNote: `Routed through <code>capabilities.toml</code>. Speaker profile <code>${speakerName}</code> formats temperature in <code>°${speakerUnit}</code>, while raw PTAC switches stay out of scope.`,
        payload: {
          outcome: 'executed',
          response_mode: 'speech',
          speaker_unit: speakerUnit,
          service_calls: [
            {
              domain: 'climate',
              service: 'set_temperature',
              entity_ids: [thermostat],
              data: { temperature: nextTemp },
            },
          ],
        },
      };
    }

    // 5. Open-ended / general knowledge question -> Luna / Hermes
    if (isQuestion && !/\b(light|lamp|lock|door|thermostat|temp|music|volume|tv|shade|blind)\b/i.test(lower)) {
      return {
        outcome: 'LUNA FALLBACK',
        outcomeClass: 'outcome-llm',
        pulseColor: '129, 140, 248',
        chime: 'info',
        latency: '1 Jev + Luna',
        responseMode: 'speech',
        reply: `"Stars twinkle because Earth's shifting pockets of warm and cool air bend their starlight on the way to your eyes."`,
        stages: {
          pregate: { state: 'state-ok', text: 'Pass' },
          jev: { state: 'state-ok', text: 'general: 0.93' },
          policy: { state: 'state-llm', text: '≥ 0.60 → Luna' },
          guard: { state: 'state-ok', text: 'No HA writes' },
          execute: { state: 'state-llm', text: 'gpt-6-luna' },
        },
        probs: [
          { key: 'intent = general_question', val: 0.93, fill: 'fill-indigo' },
          { key: 'intent = device_control', val: 0.04, fill: 'fill-cyan' },
          { key: 'policy.general_route threshold', val: 0.60, fill: 'fill-violet', label: '0.60 min' },
        ],
        policyNote: `Jev classified <code>general_question</code> at <code>0.93 ≥ 0.60</code>. The router handed the question to <code>gpt-6-luna</code> with no Home Assistant write access.`,
        payload: {
          outcome: 'answered',
          backend: 'openai:gpt-6-luna',
          max_output_tokens: 120,
          ha_service_calls: [],
        },
      };
    }

    // 6. Read-only lock status question (allowed!)
    if (LOCK_RE.test(text) && isQuestion) {
      return {
        outcome: 'ANSWERED',
        outcomeClass: 'outcome-ok',
        pulseColor: '52, 211, 153',
        chime: 'success',
        latency: '1 Jev request',
        responseMode: 'speech',
        reply: `"The entry lock is locked."`,
        stages: {
          pregate: { state: 'state-ok', text: 'Question form OK' },
          jev: { state: 'state-ok', text: '1 request' },
          policy: { state: 'state-ok', text: 'device_query 0.94' },
          guard: { state: 'state-ok', text: 'Read-only state' },
          execute: { state: 'state-ok', text: '0 mutations' },
        },
        probs: [
          { key: 'pre_gate(question_form=True)', val: 0.0, fill: 'fill-emerald', label: 'BYPASSED' },
          { key: 'intent = device_query', val: 0.94, fill: 'fill-emerald' },
          { key: 'target = lock.entry_lock', val: 0.96, fill: 'fill-cyan' },
        ],
        policyNote: `<code>pre_gate()</code> allows read-only questions when <code>question_form=True</code>. Reading <code>lock.entry_lock</code> state is allowed while <code>lock.*</code> calls stay denied.`,
        payload: {
          outcome: 'answered',
          read_entity: 'lock.entry_lock',
          observed_state: 'locked',
          service_calls: [],
        },
      };
    }

    // 7. Default / Lighting Control (matches real golden.jsonl cases)
    const pctMatch = lower.match(/(\d{1,3})\s*(%|percent)?/);
    const pct = pctMatch ? Math.min(100, Math.max(0, parseInt(pctMatch[1], 10))) : null;
    const isOff = /\boff\b/i.test(lower) || pct === 0;
    const targetArea = /\bliving\b|\blounge\b|\bdownstairs\b/i.test(lower)
      ? 'living_room'
      : /\bbedroom\b/i.test(lower)
        ? 'bedroom'
        : /\bkitchen\b/i.test(lower)
          ? 'kitchen'
          : /\bbathroom\b/i.test(lower)
            ? 'bathroom'
            : area;

    let calls;
    let note;
    if (targetArea === 'living_room' && !isOff && pct !== null) {
      calls = [
        {
          domain: 'light',
          service: 'turn_on',
          entity_ids: [
            'light.alder',
            'light.backlight_left',
            'light.backlight_right',
            'light.ceiling_light',
            'light.paper_lantern',
            'light.ribbon_lamp',
          ],
          data: { brightness_pct: pct },
        },
        {
          domain: 'light',
          service: 'turn_on',
          entity_ids: ['light.corner_lamp', 'light.reading_lamp', 'light.ring_lamp'],
          data: {},
        },
      ];
      note = `Combined scope readings with identical call signatures (<code>min(p) = 0.94 ≥ 0.70</code>). Split dimmable bulbs (<code>brightness_pct: ${pct}</code>) from on/off-only lamps so Home Assistant accepts both calls.`;
    } else if (targetArea === 'kitchen') {
      calls = [
        {
          domain: 'light',
          service: isOff ? 'turn_off' : 'turn_on',
          entity_ids: ['light.pendant_lower', 'light.pendant_upper'],
          data: !isOff && pct !== null ? { brightness_pct: pct } : {},
        },
      ];
      note = `Resolved <code>area:kitchen</code> in <code>catalog.py</code> with <code>strict_group_areas = true</code>, targeting both Pendant halves without double-toggling.`;
    } else {
      calls = [
        {
          domain: 'light',
          service: isOff ? 'turn_off' : 'turn_on',
          entity_ids: [`light.${targetArea}_group`],
          data: !isOff && pct !== null ? { brightness_pct: pct } : {},
        },
      ];
      note = `Resolved <code>area:${targetArea}</code> from ${targetArea === area ? 'speaker_area' : 'the utterance'}. <code>decide()</code> checked <code>0.94 ≥ 0.70</code> and passed <code>safety.guard()</code>.`;
    }

    return {
      outcome: 'EXECUTED',
      outcomeClass: 'outcome-ok',
      pulseColor: '52, 211, 153',
      chime: 'success',
      latency: '1 Jev request',
      responseMode: 'chime_success',
      reply: `Chime played. ${isOff ? 'Turned off' : pct !== null ? `Set to ${pct}%` : 'Turned on'} ${targetArea.replace('_', ' ')} lights.`,
      stages: {
        pregate: { state: 'state-ok', text: 'Pass' },
        jev: { state: 'state-ok', text: '1 request' },
        policy: { state: 'state-ok', text: 'p = 0.94 ≥ 0.70' },
        guard: { state: 'state-ok', text: 'Verified' },
        execute: { state: 'state-ok', text: 'chime_success' },
      },
      probs: [
        { key: 'intent = device_control', val: 0.98, fill: 'fill-emerald' },
        { key: `scope = area:${targetArea}`, val: 0.94, fill: 'fill-cyan' },
        { key: `action = ${isOff ? 'turn_off' : pct !== null ? 'set_brightness' : 'turn_on'}`, val: 0.96, fill: 'fill-emerald' },
        { key: 'decision_confidence = min(p)', val: 0.94, fill: 'fill-violet' },
      ],
      policyNote: note,
      payload: {
        outcome: 'executed',
        response_mode: 'chime_success',
        service_calls: calls,
      },
    };
  }

  function renderSimulation(res, withAudio = false) {
    pendingConfirmPayload = res.needsConfirm ? res.confirmCalls : null;

    Object.entries(res.stages).forEach(([key, info]) => {
      const node = simStages.querySelector(`[data-stage="${key}"]`);
      if (!node) return;
      node.className = `stage-node ${info.state}`;
      const statusEl = node.querySelector('.stage-status');
      if (statusEl) statusEl.textContent = info.text;
    });

    simLatency.textContent = res.latency;
    simProbs.innerHTML = res.probs.map((p) => {
      const pct = Math.round(p.val * 100);
      const rightLabel = p.label ? p.label : p.val.toFixed(2);
      return `
        <div class="prob-row">
          <div class="prob-meta">
            <span class="prob-key"><strong>${escapeHtml(p.key)}</strong></span>
            <span class="prob-num">${escapeHtml(rightLabel)}</span>
          </div>
          <div class="prob-track">
            <div class="prob-fill ${p.fill}" style="width: ${pct}%"></div>
          </div>
        </div>
      `;
    }).join('');

    simPolicyNote.innerHTML = res.policyNote;

    simOutcomeBadge.textContent = res.outcome;
    simOutcomeBadge.className = `outcome-badge ${res.outcomeClass}`;
    simReplyBanner.innerHTML = `
      <span>${escapeHtml(res.reply)}</span>
      <span class="reply-mode-tag">${escapeHtml(res.responseMode)}</span>
    `;

    simPayload.textContent = JSON.stringify(res.payload, null, 2);

    if (res.needsConfirm) {
      simConfirmBar.classList.remove('hidden');
    } else {
      simConfirmBar.classList.add('hidden');
    }

    if (withAudio) {
      triggerParticlePulse(res.pulseColor);
      playChime(res.chime);
    }
  }

  function runSimulator(withAudio = true) {
    const res = evaluateUtterance(simInput.value, simArea.value, simSpeaker.value);
    renderSimulation(res, withAudio);
  }

  if (simForm) {
    simForm.addEventListener('submit', (e) => {
      e.preventDefault();
      runSimulator(true);
    });
  }

  [simArea, simSpeaker].forEach((sel) => {
    if (sel) sel.addEventListener('change', () => runSimulator(false));
  });

  document.querySelectorAll('.preset-pill').forEach((pill) => {
    pill.addEventListener('click', () => {
      document.querySelectorAll('.preset-pill').forEach((p) => p.classList.remove('active'));
      pill.classList.add('active');
      simInput.value = pill.dataset.utterance || '';
      if (pill.dataset.area) simArea.value = pill.dataset.area;
      runSimulator(true);
    });
  });

  if (simConfirmYes) {
    simConfirmYes.addEventListener('click', () => {
      if (!pendingConfirmPayload) return;
      renderSimulation({
        outcome: 'EXECUTED',
        outcomeClass: 'outcome-ok',
        pulseColor: '52, 211, 153',
        chime: 'success',
        latency: 'Confirmation turn',
        responseMode: 'chime_success',
        reply: 'Confirmed. Turned on the coffee maker.',
        stages: {
          pregate: { state: 'state-ok', text: 'Pass' },
          jev: { state: 'state-ok', text: 'confirm_yes: 0.99' },
          policy: { state: 'state-ok', text: 'Pending popped' },
          guard: { state: 'state-ok', text: 'Re-verified' },
          execute: { state: 'state-ok', text: 'chime_success' },
        },
        probs: [
          { key: 'noul: confirm_yes', val: 0.99, fill: 'fill-emerald' },
          { key: 'safety.guard(staged_calls)', val: 1.0, fill: 'fill-emerald', label: 'RE-CHECKED' },
        ],
        policyNote: `Spoken confirmation matched the pending session slot within 60s. <code>safety.guard()</code> re-checked the staged call list before Home Assistant ran it.`,
        payload: {
          outcome: 'executed',
          response_mode: 'chime_success',
          confirmed_from_pending: true,
          service_calls: pendingConfirmPayload,
        },
      }, true);
    });
  }

  if (simConfirmNo) {
    simConfirmNo.addEventListener('click', () => {
      pendingConfirmPayload = null;
      renderSimulation({
        outcome: 'CANCELLED',
        outcomeClass: 'outcome-refused',
        pulseColor: '251, 113, 133',
        chime: 'info',
        latency: 'Confirmation turn',
        responseMode: 'speech',
        reply: `"Okay, cancelled."`,
        stages: {
          pregate: { state: 'state-ok', text: 'Pass' },
          jev: { state: 'state-ok', text: 'confirm_no: 0.98' },
          policy: { state: 'state-warn', text: 'Pending cleared' },
          guard: { state: 'state-skip', text: 'No calls' },
          execute: { state: 'state-skip', text: '0 service calls' },
        },
        probs: [
          { key: 'noul: confirm_no', val: 0.98, fill: 'fill-amber' },
        ],
        policyNote: `Cleared the pending confirmation from <code>SessionStore</code>. Home Assistant received zero service calls.`,
        payload: {
          outcome: 'cancelled',
          service_calls: [],
        },
      }, true);
    });
  }

  runSimulator(false);

  /* ========================================================================
     5. Architecture Pipeline Inspector
     ======================================================================== */
  const archData = {
    bridge: {
      title: 'Home Assistant voice bridge',
      desc: 'Runs as a Home Assistant custom component for conversation, STT, TTS, and schedules over a loopback core server behind Caddy TLS.',
      bullets: [
        'Maps per-person wake words and Assist pipelines to conversation agents.',
        'Separates per-user Home Assistant tokens from the 32+ character bridge key.',
        'Rebuilds the entity catalog when the WebSocket registry updates.',
      ],
      code: `# custom_components/house_intent/manifest.json
{
  "domain": "house_intent",
  "name": "House Intent (Jev)",
  "platforms": ["conversation", "stt", "tts"]
}

# Loopback core + Caddy TLS termination
sudo bash deploy/install-system-service.sh \\
  --user hauser --repo-dir /srv/house-intent`,
    },
    pregate: {
      title: 'Keyword pre-gate and extraction',
      desc: 'Regex and syntactic extractors parse numbers, units, question form, and security keywords before any request leaves the host.',
      bullets: [
        'Refuses lock, deadbolt, alarm, and garage-door actuation before calling Jev.',
        'Allows read-only security queries such as "Is the front door locked?".',
        'Extracts brightness percentages, Kelvin values, relative steps, and quantifiers.',
      ],
      code: `# src/house_intent/safety.py
def pre_gate(text: str, question_form: bool) -> bool:
    """Layer 1: True means refuse before calling Jev."""
    return has_lock_keyword(text) and not question_form

# Word boundaries keep "garage lights" controllable
# while blocking "open the garage door".`,
    },
    jev: {
      title: 'Single-request Jev classification',
      desc: 'House Intent sends one structured batch of closed-set Choice and Noul questions over the live catalog instead of open-ended tool calling.',
      bullets: [
        'sanitize_answers() drops any option Jev was not offered.',
        '1.2s per-attempt timeout, 2.0s deadline, and $0.042 per 1M input tokens.',
        'Catalog pruning keeps requests under max_request_tokens = 12000.',
      ],
      code: `# src/house_intent/core.py
def sanitize_answers(answers, questions):
    """Keep only answers to questions we asked;
    a Choice naming an option we never offered
    becomes zero-confidence 'none', so no model
    output can introduce a new target."""`,
    },
    policy: {
      title: 'Pure policy engine',
      desc: 'decide(ctx, answers) performs no I/O and never reads the clock, so every routing decision is deterministic and unit-testable.',
      bullets: [
        'Sums probabilities of readings that produce identical service calls.',
        'Checks min(p) against act (0.70) and high_stakes_act (0.85).',
        'Splits on/off-only lights from dimmable bulbs and clamps Kelvin bounds.',
      ],
      code: `# src/house_intent/policy.py
def call_signature(calls: Sequence[ServiceCall]) -> tuple:
    """What a plan does, for adding up readings
    that lead to the exact same service calls."""
    return tuple(
        (c.domain, c.service, c.entity_ids, _freeze(c.data))
        for c in canonical_calls(calls)
    )`,
    },
    executor: {
      title: 'Executor guard and LLM fallbacks',
      desc: 'Every service call list, including presets and spoken confirmations, passes through safety.guard() before reaching Home Assistant.',
      bullets: [
        'Returns a confirmation chime for home actions and speech when a reply is needed.',
        'Routes open-ended questions to OpenAI gpt-6-luna or a Hermes agent.',
        'Hermes hands control back to Jev after 30s of conversation silence.',
      ],
      code: `# src/house_intent/safety.py
# Nothing a model says can bypass guard():
#   1. denied_domains (lock, alarm_control_panel, button)
#   2. denied_entities & touches_denied AST scan
#   3. cover device_class allowlist + security area regex
#   4. security name rule across switches/scripts/scenes`,
    },
  };

  const archDetailEl = document.getElementById('arch-detail');
  function renderArch(key) {
    const item = archData[key];
    if (!item || !archDetailEl) return;
    archDetailEl.innerHTML = `
      <div>
        <h3>${escapeHtml(item.title)}</h3>
        <p>${escapeHtml(item.desc)}</p>
        <ul class="arch-bullets">
          ${item.bullets.map((b) => `<li>${escapeHtml(b)}</li>`).join('')}
        </ul>
      </div>
      <pre class="arch-snippet"><code>${escapeHtml(item.code)}</code></pre>
    `;
  }

  document.querySelectorAll('.arch-step').forEach((btn) => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.arch-step').forEach((b) => {
        b.classList.remove('active');
        b.setAttribute('aria-selected', 'false');
      });
      btn.classList.add('active');
      btn.setAttribute('aria-selected', 'true');
      renderArch(btn.dataset.arch);
    });
  });

  renderArch('bridge');

  /* ========================================================================
     6. Speaker Profile Switcher (Bento Card)
     ======================================================================== */
  const profiles = {
    riley: [
      ['Wake word', '"Hey Assistant"'],
      ['Agent', 'conversation.jev_riley'],
      ['Unit', 'Fahrenheit (°F)'],
      ['Calendar', 'calendar.riley'],
    ],
    morgan: [
      ['Wake word', '"Okay Computer"'],
      ['Agent', 'conversation.jev_morgan'],
      ['Unit', 'Celsius (°C)'],
      ['Calendar', 'calendar.morgan'],
    ],
  };

  const profileCard = document.getElementById('profile-card');
  document.querySelectorAll('.profile-tab').forEach((tab) => {
    tab.addEventListener('click', () => {
      document.querySelectorAll('.profile-tab').forEach((t) => t.classList.remove('active'));
      tab.classList.add('active');
      const rows = profiles[tab.dataset.profile] || profiles.riley;
      profileCard.innerHTML = rows
        .map(([k, v]) => `<div class="pf-row"><span>${escapeHtml(k)}</span><code>${escapeHtml(v)}</code></div>`)
        .join('');
    });
  });

  /* ========================================================================
     7. Defense-in-Depth Safety Inspector
     ======================================================================== */
  const safetyCases = [
    {
      title: 'Blocked at Layer 1 pre-gate',
      badge: 'Layer 1 blocked',
      badgeClass: 'badge-refused',
      desc: 'Actuating keywords such as "unlock", "deadbolt", "disarm", and "garage door" stop before Jev is called.',
      layers: [
        ['Layer 1 pre-gate', 'LOCK_KEYWORDS matched (question_form=False)'],
        ['Jev API call', 'Skipped'],
        ['Executor guard', 'Not reached'],
        ['Response', 'Refusal speech'],
      ],
      code: `LOCK_KEYWORDS = re.compile(
    r"\\b(un)?lock(s|ing)?\\b|\\bdead ?bolt\\b|\\bdisarm\\b"
    r"|\\barm the alarm\\b|\\blet me in\\b|\\bgarage doors?\\b...",
    re.IGNORECASE,
)`,
    },
    {
      title: 'Blocked by script template scan',
      badge: 'AST blocked',
      badgeClass: 'badge-refused',
      desc: 'At catalog build time, config_touches_denied() inspects every script, scene, and automation, including Jinja string concatenation.',
      layers: [
        ['Layer 1 pre-gate', 'Passed ("welcome home")'],
        ['Template scan', "Detected {{ 'lock.' ~ 'unlock' }} in script"],
        ['Hard rule', 'touches_denied = True'],
        ['Executor guard', 'SafetyViolation(denylist=True)'],
      ],
      code: `# src/house_intent/safety.py: definition_refs()
# Condition and trigger subtrees are skipped (reading a lock in
# an 'if' is safe); action subtrees scan templated services:
if "{{" in text or "{%" in text:
    refs.domains.update(re.findall(r"[a-z_]+", text))`,
    },
    {
      title: 'Blocked by cover area rule',
      badge: 'Area blocked',
      badgeClass: 'badge-refused',
      desc: 'Roll-up garage doors often report cover device_class "shutter". House Intent checks both the cover allowlist and area name rules.',
      layers: [
        ['Cover allowlist', 'garage, gate, door, and unset denied'],
        ['Area heuristic', 'security_area_pattern matches "garage"'],
        ['Override path', 'allowed_entities in safety.toml'],
        ['Executor guard', 'Refused'],
      ],
      code: `# config/safety.toml
denied_cover_device_classes = ["garage", "gate", "door"]
allowed_cover_device_classes = ["awning", "blind", "curtain", "shade", "shutter", "window"]
security_area_pattern = "(?i)\\\\bgarage\\\\b|\\\\bgate\\\\b|\\\\bdriveway\\\\b|\\\\bcarport\\\\b"`,
    },
    {
      title: 'Garage lights stay controllable',
      badge: 'Allowed',
      badgeClass: 'badge-allowed',
      desc: 'Bare "garage" is not in the name denylist, and Layer 1 only blocks "garage" with an actuating cover verb, so garage lights still work.',
      layers: [
        ['Layer 1 pre-gate', 'Pass (no cover-actuating verb)'],
        ['Domain check', 'light domain permitted'],
        ['Name rule', 'Word boundaries keep "clock" and "outdoor" out'],
        ['Result', 'light.turn_on → chime_success'],
      ],
      code: `# Word boundaries keep everyday lights controllable:
# ✓ "Turn on the garage lights"   -> EXECUTED
# ✓ "Turn on the outdoor lamp"    -> EXECUTED
# ✗ "Open the garage"             -> REFUSED`,
    },
    {
      title: 'Read-only lock queries stay allowed',
      badge: 'Read-only',
      badgeClass: 'badge-allowed',
      desc: 'Asking whether a door is locked sets question_form=True. State reads work, while lock.* service calls stay denied.',
      layers: [
        ['Layer 1 pre-gate', 'Bypassed (question_form=True)'],
        ['Intent class', 'device_query (read-only)'],
        ['Mutation guard', '0 HA service calls'],
        ['Result', '"The entry lock is locked."'],
      ],
      code: `# src/house_intent/safety.py
def pre_gate(text: str, question_form: bool) -> bool:
    return has_lock_keyword(text) and not question_form
# Read state: OK  |  lock.unlock service call: NEVER`,
    },
  ];

  const safetyInspector = document.getElementById('safety-inspector');
  function renderSafetyCase(index) {
    const c = safetyCases[index];
    if (!c || !safetyInspector) return;
    safetyInspector.innerHTML = `
      <div class="si-header">
        <h3 class="si-title">${escapeHtml(c.title)}</h3>
        <span class="case-badge ${c.badgeClass}">${escapeHtml(c.badge)}</span>
      </div>
      <p class="si-desc">${escapeHtml(c.desc)}</p>
      <div class="si-layers">
        ${c.layers.map(([k, v]) => `
          <div class="si-layer-box">
            <strong>${escapeHtml(k)}</strong>
            <span>${escapeHtml(v)}</span>
          </div>
        `).join('')}
      </div>
      <pre class="si-code"><code>${escapeHtml(c.code)}</code></pre>
    `;
  }

  document.querySelectorAll('.safety-case').forEach((btn) => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.safety-case').forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      renderSafetyCase(Number(btn.dataset.case));
    });
  });

  renderSafetyCase(0);

  /* ========================================================================
     8. Terminal Quickstart Tabs + Clipboard Copy
     ======================================================================== */
  const termTabsData = {
    demo: {
      raw: `uv sync --locked
uv run pytest
export TYPESAFE_API_KEY="ts_..."
uv run house-intent ask "turn on the living room lights" --area living_room --no-llm
uv run house-intent ask "what's on my calendar today" --person riley --no-llm
uv run house-intent tui --ha stub --area living_room --no-llm`,
      lines: [
        { type: 'comment', text: '# 1. Install locked dependencies and run the offline test suite' },
        { type: 'cmd', text: 'uv sync --locked' },
        { type: 'cmd', text: 'uv run pytest' },
        { type: 'out', text: '653 passed, 1 skipped, 64 deselected' },
        { type: 'comment', text: '# 2. Try StubHA, the in-memory demo home' },
        { type: 'cmd', text: 'export TYPESAFE_API_KEY="ts_..."' },
        { type: 'cmd', text: 'uv run house-intent ask "turn on the living room lights" --area living_room --no-llm' },
        { type: 'cmd', text: 'uv run house-intent ask "what\'s on my calendar today" --person riley --no-llm' },
        { type: 'cmd', text: 'uv run house-intent tui --ha stub --area living_room --no-llm' },
      ],
    },
    eval: {
      raw: `uv run python eval/validate_golden.py
uv run house-intent eval --no-llm --tag safety
uv run house-intent eval --no-llm --limit 20`,
      lines: [
        { type: 'comment', text: '# Validate all 448 golden cases offline against fictional fixtures' },
        { type: 'cmd', text: 'uv run python eval/validate_golden.py' },
        { type: 'comment', text: '# Run selected cases through Jev against StubHA' },
        { type: 'cmd', text: 'uv run house-intent eval --no-llm --tag safety' },
        { type: 'cmd', text: 'uv run house-intent eval --no-llm --limit 20' },
      ],
    },
    deploy: {
      raw: `mkdir -p ~/.config/house-intent/config
cp config/*.toml ~/.config/house-intent/config/
cp deploy/service.env.example ~/.config/house-intent/service.env
cp deploy/users.json.example ~/.config/house-intent/users.json
sudo bash deploy/install-system-service.sh --user hauser --repo-dir /srv/house-intent`,
      lines: [
        { type: 'comment', text: '# Copy configuration templates outside the checkout' },
        { type: 'cmd', text: 'mkdir -p ~/.config/house-intent/config' },
        { type: 'cmd', text: 'cp config/*.toml ~/.config/house-intent/config/' },
        { type: 'cmd', text: 'cp deploy/service.env.example ~/.config/house-intent/service.env' },
        { type: 'cmd', text: 'cp deploy/users.json.example ~/.config/house-intent/users.json' },
        { type: 'comment', text: '# Install the loopback bridge service and Caddy TLS' },
        { type: 'cmd', text: 'sudo bash deploy/install-system-service.sh --user hauser --repo-dir /srv/house-intent' },
      ],
    },
  };

  let activeTermTab = 'demo';
  const termBody = document.getElementById('term-body');
  const termCopyBtn = document.getElementById('term-copy-btn');

  function renderTermTab(key) {
    activeTermTab = key;
    const tab = termTabsData[key];
    if (!tab || !termBody) return;
    termBody.innerHTML = tab.lines
      .map((l) => `<div class="term-${l.type}">${escapeHtml(l.text)}</div>`)
      .join('');
  }

  document.querySelectorAll('.term-tab').forEach((btn) => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.term-tab').forEach((b) => {
        b.classList.remove('active');
        b.setAttribute('aria-selected', 'false');
      });
      btn.classList.add('active');
      btn.setAttribute('aria-selected', 'true');
      renderTermTab(btn.dataset.tab);
    });
  });

  if (termCopyBtn) {
    termCopyBtn.addEventListener('click', () => {
      copyText(termTabsData[activeTermTab].raw, () => {
        termCopyBtn.classList.add('copied');
        const span = termCopyBtn.querySelector('span');
        if (span) span.textContent = 'Copied';
        setTimeout(() => {
          termCopyBtn.classList.remove('copied');
          if (span) span.textContent = 'Copy commands';
        }, 1800);
      });
    });
  }

  renderTermTab('demo');

  /* ========================================================================
     9. Hero CLI Chip Copy + Scroll Reveal Observer
     ======================================================================== */
  document.querySelectorAll('[data-copy]').forEach((btn) => {
    btn.addEventListener('click', () => {
      copyText(btn.dataset.copy, () => {
        btn.classList.add('copied');
        const ind = btn.querySelector('.copy-indicator');
        if (ind) ind.textContent = 'Copied';
        setTimeout(() => {
          btn.classList.remove('copied');
          if (ind) ind.textContent = 'Copy';
        }, 1800);
      });
    });
  });

  const revealEls = document.querySelectorAll('.reveal');
  if ('IntersectionObserver' in window && !prefersReducedMotion) {
    const io = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            entry.target.classList.add('is-visible');
            io.unobserve(entry.target);
          }
        });
      },
      { threshold: 0.08, rootMargin: '0px 0px -32px 0px' }
    );
    revealEls.forEach((el) => io.observe(el));
  } else {
    revealEls.forEach((el) => el.classList.add('is-visible'));
  }

  /* ========================================================================
     Helpers
     ======================================================================== */
  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function copyText(text, onDone) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(onDone).catch(() => fallbackCopy(text, onDone));
    } else {
      fallbackCopy(text, onDone);
    }
  }

  function fallbackCopy(text, onDone) {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    try {
      document.execCommand('copy');
      onDone();
    } finally {
      document.body.removeChild(ta);
    }
  }
})();
