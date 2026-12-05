/* Shared deterministic House Intent simulator + Web Audio chime for all prototypes */
window.HouseIntentEngine = (() => {
  'use strict';

  const LOCK_RE = /\b(un)?lock(s|ing)?\b|\bdead ?bolt\b|\bdisarm\b|\barm the alarm\b|\blet me in\b|\bgarage doors?\b|\b(open|close|shut|raise|lift|lower|toggle|trigger).*\b(garage|gates?)\b|\b(garage|gates?)\b.*\b(open|close|shut|raise|lift|lower|toggle|trigger)\b/i;
  const QUESTION_RE = /^\s*(is|are|was|were|did|do|does|can|could|what|why|how|who|when|where)\b|\?\s*$/i;

  const SCENARIOS = [
    {
      id: 'dim_living',
      label: 'Dim living room 30%',
      utterance: 'Dim the living room lights to 30%',
      area: 'living_room',
      person: 'riley',
    },
    {
      id: 'lock_refused',
      label: 'Unlock front door',
      utterance: 'Unlock the front door',
      area: 'living_room',
      person: 'riley',
    },
    {
      id: 'kelvin_warmer',
      label: 'Bedroom warmer',
      utterance: 'Make the bedroom lights warmer',
      area: 'bedroom',
      person: 'riley',
    },
    {
      id: 'shades_open',
      label: 'Open bedroom shades',
      utterance: 'Open the bedroom shades',
      area: 'bedroom',
      person: 'riley',
    },
    {
      id: 'espresso_confirm',
      label: 'Espresso machine',
      utterance: 'Turn on the espresso machine',
      area: 'kitchen',
      person: 'riley',
    },
    {
      id: 'lock_query',
      label: 'Is front door locked?',
      utterance: 'Is the front door locked?',
      area: 'living_room',
      person: 'riley',
    },
    {
      id: 'calendar_private',
      label: 'My calendar today',
      utterance: "What's on my calendar today?",
      area: 'living_room',
      person: 'riley',
    },
    {
      id: 'luna_general',
      label: 'Why do stars twinkle?',
      utterance: 'Why do stars twinkle?',
      area: 'living_room',
      person: 'riley',
    },
  ];

  function evaluate(rawText, area = 'living_room', speaker = 'riley') {
    const text = (rawText || '').trim();
    const lower = text.toLowerCase();
    const isQuestion = QUESTION_RE.test(text);
    const unit = speaker === 'morgan' ? 'C' : 'F';
    const speakerName = speaker === 'morgan' ? 'Morgan' : speaker === 'riley' ? 'Riley' : 'Anonymous';

    // Layer 1: Pre-gate security block (non-question)
    if (LOCK_RE.test(text) && !isQuestion) {
      return {
        kind: 'blocked',
        outcome: 'REFUSED',
        layer: 'Layer 1 pre-gate',
        confidence: 1.0,
        threshold: null,
        requests: '0 Jev calls',
        mode: 'speech',
        reply: "I can't control locks, alarms, or garage doors by voice.",
        room: 'entry',
        visual: { room: 'entry', state: 'blocked', lockShield: true },
        probs: [
          { name: 'LOCK_KEYWORDS', p: 1.0, tone: 'rose' },
          { name: 'denied_domains', p: 1.0, tone: 'rose' },
        ],
        calls: [],
        summary: 'Stopped in safety.py before Jev was called.',
      };
    }

    // Read-only lock status query
    if (LOCK_RE.test(text) && isQuestion) {
      return {
        kind: 'read',
        outcome: 'ANSWERED',
        layer: 'Read-only query',
        confidence: 0.94,
        threshold: 0.70,
        requests: '1 Jev call',
        mode: 'speech',
        reply: 'The entry lock is locked.',
        room: 'entry',
        visual: { room: 'entry', state: 'read', lockScan: true },
        probs: [
          { name: 'device_query', p: 0.94, tone: 'cyan' },
          { name: 'lock.entry_lock', p: 0.96, tone: 'emerald' },
        ],
        calls: [],
        read: { entity_id: 'lock.entry_lock', state: 'locked' },
        summary: 'question_form=True bypassed pre-gate with zero writes.',
      };
    }

    // High-stakes confirmation: coffee / espresso
    if (/\b(coffee|espresso)\b/i.test(lower) && !/\boff\b|\bstop\b/i.test(lower)) {
      return {
        kind: 'confirm',
        outcome: 'CONFIRM',
        layer: 'High-stakes gate',
        confidence: 0.81,
        threshold: 0.85,
        requests: '1 Jev call',
        mode: 'speech',
        reply: 'Turn on the coffee maker?',
        room: 'kitchen',
        needsConfirm: true,
        visual: { room: 'kitchen', state: 'confirm', coffee: 'pending' },
        probs: [
          { name: 'device_control', p: 0.96, tone: 'cyan' },
          { name: 'switch.demo_coffee_maker', p: 0.81, tone: 'amber' },
          { name: 'high_stakes_act min', p: 0.85, tone: 'violet' },
        ],
        calls: [
          { domain: 'switch', service: 'turn_on', entity_ids: ['switch.demo_coffee_maker'], data: {} },
        ],
        summary: 'p = 0.81 < 0.85 threshold. Paused in 60s confirmation slot.',
      };
    }

    // Shades / blinds (allowed cover)
    if (/\b(shade|shades|blind|blinds|curtain|curtains)\b/i.test(lower)) {
      const closing = /\b(close|shut|down|lower)\b/i.test(lower);
      return {
        kind: 'executed',
        outcome: 'EXECUTED',
        layer: 'Cover allowlist',
        confidence: 0.93,
        threshold: 0.70,
        requests: '1 Jev call',
        mode: 'chime_success',
        reply: closing ? 'Closed bedroom shades.' : 'Opened bedroom shades.',
        room: 'bedroom',
        visual: { room: 'bedroom', state: 'executed', shades: closing ? 'closed' : 'open' },
        probs: [
          { name: 'device_control', p: 0.96, tone: 'emerald' },
          { name: 'cover.bedroom_shade*', p: 0.93, tone: 'cyan' },
          { name: 'device_class = shade', p: 1.0, tone: 'emerald' },
        ],
        calls: [
          {
            domain: 'cover',
            service: closing ? 'close_cover' : 'open_cover',
            entity_ids: ['cover.bedroom_shade_left', 'cover.bedroom_shade_right'],
            data: {},
          },
        ],
        summary: 'device_class=shade passed Layer 2 cover allowlist.',
      };
    }

    // Ambiguous lamp -> Clarify
    if (/^\s*turn (on|off) the lamp\s*$/i.test(text)) {
      return {
        kind: 'confirm',
        outcome: 'CLARIFY',
        layer: 'Disambiguation',
        confidence: 0.48,
        threshold: 0.70,
        requests: '1 Jev call',
        mode: 'speech',
        reply: 'Which lamp: Corner Lamp, Reading Lamp, or Ring Lamp?',
        room: area,
        visual: { room: area, state: 'confirm' },
        probs: [
          { name: 'light.corner_lamp', p: 0.34, tone: 'amber' },
          { name: 'light.reading_lamp', p: 0.33, tone: 'amber' },
          { name: 'light.ring_lamp', p: 0.31, tone: 'amber' },
        ],
        calls: [],
        summary: 'Split probability across sibling lamps triggered clarify.',
      };
    }

    // Calendar private isolation
    if (/\b(calendar|schedule|meeting|events?|agenda)\b/i.test(lower)) {
      const calId = speaker === 'morgan' ? 'calendar.morgan' : 'calendar.riley';
      return {
        kind: 'read',
        outcome: 'ANSWERED',
        layer: 'people.toml read',
        confidence: 0.95,
        threshold: 0.70,
        requests: '1 Jev call',
        mode: 'speech',
        reply: speaker === 'anonymous'
          ? 'Household calendar: Dentist at 2:00 PM, Dinner with Sam at 7:00 PM.'
          : `${speakerName}: Design Review at 11:00 AM, Dinner with Sam at 7:00 PM.`,
        room: area,
        visual: { room: area, state: 'read', calendar: true },
        probs: [
          { name: 'calendar_query', p: 0.97, tone: 'violet' },
          { name: calId, p: 0.95, tone: 'cyan' },
        ],
        calls: [],
        read: { service: 'calendar.get_events', entity_id: calId },
        summary: 'calendar.* stays outside Jev voice scope; read via guard_read().',
      };
    }

    // Weather / per-person units
    if (/\b(weather|forecast|rain|outside)\b/i.test(lower)) {
      const tempStr = unit === 'C' ? '18°C' : '64°F';
      return {
        kind: 'read',
        outcome: 'ANSWERED',
        layer: 'Speaker unit',
        confidence: 0.96,
        threshold: 0.70,
        requests: '1 Jev call',
        mode: 'speech',
        reply: `Partly cloudy and ${tempStr} today.`,
        room: area,
        visual: { room: area, state: 'read' },
        probs: [
          { name: 'weather_query', p: 0.96, tone: 'cyan' },
          { name: `unit = °${unit} (${speakerName})`, p: 1.0, tone: 'emerald' },
        ],
        calls: [],
        read: { service: 'weather.get_forecasts', entity_id: 'weather.forecast_home', unit },
        summary: `Formatted in °${unit} for speaker profile ${speakerName}.`,
      };
    }

    // Music
    if (/\b(play|music|jazz|spotify|song|pause|skip)\b/i.test(lower)) {
      return {
        kind: 'executed',
        outcome: 'EXECUTED',
        layer: 'Music Assistant',
        confidence: 0.92,
        threshold: 0.70,
        requests: '1 Jev call',
        mode: 'chime_success',
        reply: 'Playing jazz on Living Room Stereo.',
        room: 'living_room',
        visual: { room: 'living_room', state: 'executed', music: true },
        probs: [
          { name: 'media_play', p: 0.95, tone: 'violet' },
          { name: 'media_player.demo_stereo', p: 0.92, tone: 'cyan' },
        ],
        calls: [
          {
            domain: 'music_assistant',
            service: 'play_media',
            entity_ids: ['media_player.demo_stereo'],
            data: { media_id: 'jazz', media_type: 'genre' },
          },
        ],
        summary: 'Read-only search verified player pairing via scope.defaults.',
      };
    }

    // Warmer / cooler / kelvin / thermostat
    if (/\b(warm(er)?|cool(er)?|kelvin|thermostat|ac|heat|temp)\b/i.test(lower)) {
      const targetArea = /\bbedroom\b/i.test(lower) ? 'bedroom' : /\bkitchen\b/i.test(lower) ? 'kitchen' : /\bliving\b/i.test(lower) ? 'living_room' : area;
      const isClimate = /\b(thermostat|ac|air condition|heat|temp)\b/i.test(lower) && !/\blight|lamp|pendant|kelvin\b/i.test(lower);
      if (isClimate) {
        const nextTemp = unit === 'C' ? 22 : 72;
        const entity = targetArea === 'bedroom' ? 'climate.bedroom_demo_thermostat' : 'climate.living_room_demo_thermostat';
        return {
          kind: 'executed',
          outcome: 'EXECUTED',
          layer: 'Climate capability',
          confidence: 0.92,
          threshold: 0.70,
          requests: '1 Jev call',
          mode: 'speech',
          reply: `Set ${targetArea.replace('_', ' ')} thermostat to ${nextTemp}°${unit}.`,
          room: targetArea,
          visual: { room: targetArea, state: 'executed', temp: nextTemp, unit },
          probs: [
            { name: 'device_control', p: 0.97, tone: 'cyan' },
            { name: entity, p: 0.92, tone: 'emerald' },
          ],
          calls: [
            { domain: 'climate', service: 'set_temperature', entity_ids: [entity], data: { temperature: nextTemp } },
          ],
          summary: `Speaker ${speakerName} uses °${unit}; raw PTAC switches remain excluded.`,
        };
      }
      const cooler = /\bcool(er)?\b/i.test(lower);
      const kelvin = cooler ? 4500 : 2500;
      const entities = targetArea === 'kitchen' ? ['light.pendant_lower', 'light.pendant_upper'] : [`light.${targetArea}_group`];
      return {
        kind: 'executed',
        outcome: 'EXECUTED',
        layer: 'Kelvin step',
        confidence: 0.91,
        threshold: 0.70,
        requests: '1 Jev call',
        mode: 'chime_success',
        reply: `Shifted ${targetArea.replace('_', ' ')} lights to ${kelvin}K.`,
        room: targetArea,
        visual: { room: targetArea, state: 'executed', kelvin, brightness: 75 },
        probs: [
          { name: 'device_control', p: 0.96, tone: 'cyan' },
          { name: `area:${targetArea}`, p: 0.93, tone: 'cyan' },
          { name: 'color_temp_step', p: 0.91, tone: 'emerald' },
        ],
        calls: [
          { domain: 'light', service: 'turn_on', entity_ids: entities, data: { color_temp_kelvin: kelvin } },
        ],
        summary: `Applied kelvin_step=500 clamped to hardware range (${kelvin}K).`,
      };
    }

    // Open-ended question -> Luna fallback
    if (isQuestion && !/\b(light|lamp|lock|door|shade|blind|music|tv)\b/i.test(lower)) {
      return {
        kind: 'llm',
        outcome: 'LUNA FALLBACK',
        layer: 'gpt-6-luna',
        confidence: 0.93,
        threshold: 0.60,
        requests: '1 Jev + Luna',
        mode: 'speech',
        reply: "Shifting pockets of warm and cool air bend starlight as it travels through Earth's atmosphere.",
        room: area,
        visual: { room: area, state: 'llm' },
        probs: [
          { name: 'general_question', p: 0.93, tone: 'indigo' },
          { name: 'device_control', p: 0.04, tone: 'cyan' },
        ],
        calls: [],
        summary: 'Routed to gpt-6-luna with zero Home Assistant write access.',
      };
    }

    // Default: Lights
    const pctMatch = lower.match(/(\d{1,3})\s*(%|percent)?/);
    const pct = pctMatch ? Math.min(100, Math.max(0, parseInt(pctMatch[1], 10))) : null;
    const isOff = /\boff\b/i.test(lower) || pct === 0;
    const targetArea = /\bliving\b|\blounge\b|\bdownstairs\b/i.test(lower)
      ? 'living_room'
      : /\bbedroom\b/i.test(lower)
        ? 'bedroom'
        : /\bkitchen\b|\bpendant\b/i.test(lower)
          ? 'kitchen'
          : area;

    let calls;
    let summary;
    if (targetArea === 'living_room' && !isOff && pct !== null) {
      calls = [
        {
          domain: 'light',
          service: 'turn_on',
          entity_ids: ['light.alder', 'light.backlight_left', 'light.backlight_right', 'light.ceiling_light', 'light.paper_lantern', 'light.ribbon_lamp'],
          data: { brightness_pct: pct },
        },
        {
          domain: 'light',
          service: 'turn_on',
          entity_ids: ['light.corner_lamp', 'light.reading_lamp', 'light.ring_lamp'],
          data: {},
        },
      ];
      summary = `Split dimmable bulbs (${pct}%) from on/off-only lamps in one Jev call.`;
    } else if (targetArea === 'kitchen') {
      calls = [
        {
          domain: 'light',
          service: isOff ? 'turn_off' : 'turn_on',
          entity_ids: ['light.pendant_lower', 'light.pendant_upper'],
          data: !isOff && pct !== null ? { brightness_pct: pct } : {},
        },
      ];
      summary = 'Resolved both Pendant halves via strict_group_areas.';
    } else {
      calls = [
        {
          domain: 'light',
          service: isOff ? 'turn_off' : 'turn_on',
          entity_ids: [`light.${targetArea}_group`],
          data: !isOff && pct !== null ? { brightness_pct: pct } : {},
        },
      ];
      summary = `Verified min(p) = 0.94 ≥ 0.70 and passed safety.guard().`;
    }

    return {
      kind: 'executed',
      outcome: 'EXECUTED',
      layer: 'Capability split',
      confidence: 0.94,
      threshold: 0.70,
      requests: '1 Jev call',
      mode: 'chime_success',
      reply: `${isOff ? 'Turned off' : pct !== null ? `Dimmed to ${pct}%` : 'Turned on'} ${targetArea.replace('_', ' ')} lights.`,
      room: targetArea,
      visual: {
        room: targetArea,
        state: 'executed',
        brightness: isOff ? 0 : pct !== null ? pct : 90,
        kelvin: 3200,
      },
      probs: [
        { name: 'device_control', p: 0.98, tone: 'emerald' },
        { name: `area:${targetArea}`, p: 0.94, tone: 'cyan' },
        { name: isOff ? 'turn_off' : pct !== null ? 'set_brightness' : 'turn_on', p: 0.96, tone: 'emerald' },
      ],
      calls,
      summary,
    };
  }

  let audioCtx = null;
  function playChime(kind) {
    try {
      const Ctor = window.AudioContext || window.webkitAudioContext;
      if (!Ctor) return;
      if (!audioCtx) audioCtx = new Ctor();
      if (audioCtx.state === 'suspended') audioCtx.resume();
      const now = audioCtx.currentTime;
      const tone = (freq, delay, dur, peak) => {
        const osc = audioCtx.createOscillator();
        const gain = audioCtx.createGain();
        osc.type = 'sine';
        osc.frequency.setValueAtTime(freq, now + delay);
        gain.gain.setValueAtTime(0.0001, now + delay);
        gain.gain.exponentialRampToValueAtTime(peak, now + delay + 0.015);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + delay + dur);
        osc.connect(gain);
        gain.connect(audioCtx.destination);
        osc.start(now + delay);
        osc.stop(now + delay + dur + 0.02);
      };
      if (kind === 'blocked') {
        tone(220, 0, 0.16, 0.045);
        tone(174.6, 0.09, 0.22, 0.04);
      } else if (kind === 'confirm') {
        tone(523.25, 0, 0.18, 0.04);
        tone(587.33, 0.08, 0.22, 0.035);
      } else {
        tone(659.25, 0, 0.2, 0.045);
        tone(987.77, 0.075, 0.28, 0.035);
      }
    } catch {
      // Ignore browser autoplay restrictions
    }
  }

  function copy(text, onDone) {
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

  return { SCENARIOS, evaluate, playChime, copy };
})();
