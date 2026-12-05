/**
 * Minimal Architectural Virtual Home Floorplan
 * Lets light, warmth, shade position, and subtle glow speak visually — no noisy labels or status clutter.
 */

const SVG_NS = 'http://www.w3.org/2000/svg';

function el(tag, attrs = {}, text = null) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v !== null && v !== undefined) node.setAttribute(k, String(v));
  }
  if (text !== null) node.textContent = text;
  return node;
}

export function kelvinToColor(kelvin) {
  if (!kelvin) return '#fde68a';
  if (kelvin <= 2400) return '#fb923c';
  if (kelvin <= 2900) return '#fbbf24';
  if (kelvin <= 3600) return '#fde68a';
  if (kelvin <= 4500) return '#fef9c3';
  return '#bae6fd';
}

const ROOMS = [
  { id: 'living_room', label: 'Living Room', x: 24,  y: 22,  w: 382, h: 222 },
  { id: 'kitchen',     label: 'Kitchen',     x: 416, y: 22,  w: 186, h: 222 },
  { id: 'front',       label: 'Entryway',    x: 612, y: 22,  w: 184, h: 112 },
  { id: 'bathroom',    label: 'Bathroom',    x: 612, y: 144, w: 184, h: 222 },
  { id: 'bedroom',     label: 'Bedroom',     x: 24,  y: 254, w: 578, h: 112 },
];

const DEVICES = {
  // Living Room
  'light.alder':                       { x: 76,  y: 88,  kind: 'bulb',    label: 'Alder' },
  'light.ceiling_light':               { x: 204, y: 120, kind: 'bulb',    label: 'Ceiling' },
  'light.paper_lantern':               { x: 342, y: 88,  kind: 'bulb',    label: 'Lantern' },
  'light.corner_lamp':                 { x: 76,  y: 192, kind: 'bulb',    label: 'Corner' },
  'light.reading_lamp':                { x: 168, y: 192, kind: 'bulb',    label: 'Reading' },
  'light.ribbon_lamp':                 { x: 260, y: 192, kind: 'bulb',    label: 'Ribbon' },
  'media_player.demo_stereo':          { x: 350, y: 190, kind: 'speaker', label: 'Stereo' },
  'media_player.demo_tv':              { x: 204, y: 56,  kind: 'tv',      label: 'TV' },

  // Kitchen
  'light.pendant_upper':               { x: 470, y: 98,  kind: 'bulb',    label: 'Pendant U' },
  'light.pendant_lower':               { x: 548, y: 98,  kind: 'bulb',    label: 'Pendant L' },
  'light.kitchen_amber_lamp':          { x: 470, y: 190, kind: 'bulb',    label: 'Amber' },
  'switch.demo_coffee_maker':          { x: 548, y: 190, kind: 'switch',  label: 'Espresso' },

  // Entryway
  'lock.entry_lock':                   { x: 704, y: 84,  kind: 'lock',    label: 'Entry Door' },

  // Bathroom
  'light.mirror_strip':                { x: 704, y: 222, kind: 'bulb',    label: 'Vanity' },
  'light.bathroom_group':              { x: 704, y: 308, kind: 'bulb',    label: 'Bath' },

  // Bedroom
  'light.bedside_globe':               { x: 86,  y: 314, kind: 'bulb',    label: 'Globe' },
  'light.bookcase_light':              { x: 184, y: 314, kind: 'bulb',    label: 'Bookcase' },
  'light.fern_lamp':                   { x: 282, y: 314, kind: 'bulb',    label: 'Fern' },
  'cover.bedroom_shade':               { x: 406, y: 314, kind: 'shade',   label: 'Shade' },
  'media_player.demo_bedroom_speaker': { x: 526, y: 314, kind: 'speaker', label: 'Speaker' },
};

export class FloorplanView {
  constructor(svgEl, { onSelectRoom, onQuickCommand }) {
    this.svg = svgEl;
    this.onSelectRoom = onSelectRoom;
    this.onQuickCommand = onQuickCommand;
    this.selectedRoom = 'living_room';
    this.home = null;
    this.changedIds = new Set();
    this.lockRefusedPulse = false;
  }

  render(home, { changedIds = [], lockRefused = false, preferredRoom = null } = {}) {
    this.home = home;
    this.changedIds = new Set(changedIds);
    this.lockRefusedPulse = lockRefused;
    if (preferredRoom && ROOMS.some((r) => r.id === preferredRoom)) {
      this.selectedRoom = preferredRoom;
    }
    this._renderSvg();
  }

  _renderSvg() {
    const svg = this.svg;
    svg.innerHTML = '';
    const entitiesById = Object.fromEntries((this.home?.entities || []).map((e) => [e.entity_id, e]));

    const defs = el('defs');
    const blur = el('filter', { id: 'softGlow', x: '-100%', y: '-100%', width: '300%', height: '300%' });
    blur.appendChild(el('feGaussianBlur', { stdDeviation: '12' }));
    defs.appendChild(blur);
    svg.appendChild(defs);

    // Architectural Rooms
    for (const room of ROOMS) {
      const active = this.selectedRoom === room.id;
      const g = el('g', { class: 'fp-room', 'data-room': room.id });

      const roomLightsOn = (this.home?.entities || []).filter(
        (e) => e.area_id === room.id && e.domain === 'light' && e.state === 'on' && !e.is_group
      );
      const avgBri = roomLightsOn.length
        ? roomLightsOn.reduce((s, e) => s + ((e.attributes?.brightness ?? 255) / 255), 0) / roomLightsOn.length
        : 0;
      const washCol = roomLightsOn.length
        ? kelvinToColor(roomLightsOn[0].attributes?.color_temp_kelvin)
        : '#ffffff';

      g.appendChild(el('rect', {
        class: 'room-rect',
        x: room.x, y: room.y, width: room.w, height: room.h, rx: 12,
        fill: '#0a0a0e',
        stroke: active ? 'rgba(255, 255, 255, 0.24)' : 'rgba(255, 255, 255, 0.08)',
        'stroke-width': active ? '1.3' : '1',
      }));

      if (roomLightsOn.length) {
        g.appendChild(el('rect', {
          x: room.x + 1, y: room.y + 1, width: room.w - 2, height: room.h - 2, rx: 11,
          fill: washCol,
          opacity: (0.03 + avgBri * 0.075).toFixed(3),
          'pointer-events': 'none',
        }));
      }

      g.appendChild(el('text', {
        x: room.x + 14, y: room.y + 20,
        fill: active ? '#a1a1aa' : '#52525b',
        'font-size': '11',
        'font-weight': '500',
      }, room.label));

      g.addEventListener('click', () => {
        this.selectedRoom = room.id;
        this._renderSvg();
        if (this.onSelectRoom) this.onSelectRoom(room.id);
      });
      svg.appendChild(g);
    }

    // Minimalist IoT Devices
    for (const [eid, spot] of Object.entries(DEVICES)) {
      const entity = entitiesById[eid];
      if (!entity) continue;
      const changed = this.changedIds.has(eid);
      const dg = el('g', { class: 'fp-device', transform: `translate(${spot.x}, ${spot.y})` });

      if (spot.kind === 'bulb') {
        const isOn = entity.state === 'on';
        const briPct = isOn ? Math.round(((entity.attributes?.brightness ?? 255) / 255) * 100) : 0;
        const col = entity.attributes?.color_name || kelvinToColor(entity.attributes?.color_temp_kelvin);
        if (isOn) {
          dg.appendChild(el('circle', {
            r: String(16 + (briPct / 100) * 16),
            fill: col,
            opacity: String(0.18 + (briPct / 100) * 0.34),
            filter: 'url(#softGlow)',
          }));
        }
        dg.appendChild(el('circle', {
          r: '9',
          fill: isOn ? col : '#15151c',
          stroke: changed ? '#38bdf8' : isOn ? 'rgba(255,255,255,0.7)' : 'rgba(255,255,255,0.14)',
          'stroke-width': changed ? '1.8' : '1.1',
        }));
        dg.appendChild(el('text', {
          y: 23, 'text-anchor': 'middle',
          fill: isOn ? '#e4e4e7' : '#52525b',
          'font-size': '10.5',
        }, isOn && briPct < 100 ? `${spot.label} · ${briPct}%` : spot.label));
      } else if (spot.kind === 'lock') {
        const pulse = this.lockRefusedPulse;
        if (pulse) {
          dg.appendChild(el('circle', { r: '26', fill: '#fb7185', opacity: '0.26', filter: 'url(#softGlow)' }));
        }
        dg.appendChild(el('rect', {
          x: -14, y: -14, width: 28, height: 28, rx: 8,
          fill: pulse ? 'rgba(251, 113, 133, 0.16)' : '#14141b',
          stroke: pulse ? '#fb7185' : 'rgba(255,255,255,0.14)',
          'stroke-width': pulse ? '1.6' : '1',
        }));
        // Minimal padlock glyph
        dg.appendChild(el('path', {
          d: 'M -4 -2 V -5 a 4 4 0 0 1 8 0 V -2 M -5.5 -2 h 11 v 8.5 h -11 z',
          fill: 'none',
          stroke: pulse ? '#fb7185' : '#a1a1aa',
          'stroke-width': '1.4',
          'stroke-linejoin': 'round',
        }));
        dg.appendChild(el('text', {
          y: 26, 'text-anchor': 'middle',
          fill: pulse ? '#fb7185' : '#71717a',
          'font-size': '10.5',
        }, spot.label));
      } else if (spot.kind === 'switch') {
        const isOn = entity.state === 'on';
        if (isOn) {
          dg.appendChild(el('circle', { r: '22', fill: '#fbbf24', opacity: '0.24', filter: 'url(#softGlow)' }));
        }
        dg.appendChild(el('rect', {
          x: -14, y: -14, width: 28, height: 28, rx: 8,
          fill: isOn ? 'rgba(251, 191, 36, 0.2)' : '#14141b',
          stroke: isOn ? '#fbbf24' : 'rgba(255,255,255,0.14)',
          'stroke-width': isOn ? '1.5' : '1',
        }));
        // Minimal power glyph
        dg.appendChild(el('path', {
          d: 'M 0 -5 V 0 M -4.2 -2.6 a 5.2 5.2 0 1 0 8.4 0',
          fill: 'none',
          stroke: isOn ? '#fde68a' : '#71717a',
          'stroke-width': '1.5',
          'stroke-linecap': 'round',
        }));
        dg.appendChild(el('text', {
          y: 26, 'text-anchor': 'middle',
          fill: isOn ? '#e4e4e7' : '#71717a',
          'font-size': '10.5',
        }, spot.label));
      } else if (spot.kind === 'shade') {
        const pos = entity.attributes?.current_position ?? (entity.state === 'open' ? 100 : 0);
        dg.appendChild(el('rect', {
          x: -20, y: -12, width: 40, height: 24, rx: 6,
          fill: '#14141b',
          stroke: pos > 0 ? '#38bdf8' : 'rgba(255,255,255,0.14)',
          'stroke-width': pos > 0 ? '1.4' : '1',
        }));
        const closedH = Math.max(2, Math.round(((100 - pos) / 100) * 18));
        dg.appendChild(el('rect', {
          x: -17, y: -9, width: 34, height: closedH, rx: 2,
          fill: 'rgba(56, 189, 248, 0.32)',
        }));
        dg.appendChild(el('text', {
          y: 25, 'text-anchor': 'middle',
          fill: pos > 0 ? '#e4e4e7' : '#71717a',
          'font-size': '10.5',
        }, pos > 0 ? `${spot.label} · ${pos}%` : spot.label));
      } else {
        const active = entity.state === 'playing' || entity.state === 'on';
        if (active) {
          dg.appendChild(el('circle', { r: '22', fill: '#c084fc', opacity: '0.24', filter: 'url(#softGlow)' }));
        }
        dg.appendChild(el('rect', {
          x: -15, y: -12, width: 30, height: 24, rx: 7,
          fill: active ? 'rgba(192, 132, 252, 0.18)' : '#14141b',
          stroke: active ? '#c084fc' : 'rgba(255,255,255,0.14)',
          'stroke-width': active ? '1.4' : '1',
        }));
        dg.appendChild(el('path', {
          d: spot.kind === 'tv' ? 'M -6 -4 h 12 v 8 h -12 z' : 'M -5 3 v -6 m 5 8 v -10 m 5 7 v -4',
          fill: 'none',
          stroke: active ? '#e9d5ff' : '#71717a',
          'stroke-width': '1.5',
          'stroke-linecap': 'round',
        }));
        dg.appendChild(el('text', {
          y: 25, 'text-anchor': 'middle',
          fill: active ? '#e4e4e7' : '#71717a',
          'font-size': '10.5',
        }, spot.label));
      }

      dg.addEventListener('click', (ev) => {
        ev.stopPropagation();
        if (this.onQuickCommand) this.onQuickCommand(entity);
      });
      svg.appendChild(dg);
    }
  }
}
