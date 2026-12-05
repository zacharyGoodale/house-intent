/* Minimal Floating Prototype Switcher */
(() => {
  'use strict';

  const PROTOS = [
    { id: 'frame', label: '1 · Frame', href: './index.html' },
    { id: 'rex', label: '2 · Terminal', href: './spatial.html' },
    { id: 'monolith', label: '3 · Monolith', href: './monolith.html' },
  ];

  const path = window.location.pathname.split('/').pop() || 'index.html';
  const currentIdx = Math.max(0, PROTOS.findIndex((p) => p.href.endsWith(path)));

  const style = document.createElement('style');
  style.textContent = `
    .proto-dock {
      position: fixed;
      left: 50%;
      bottom: 18px;
      transform: translateX(-50%);
      z-index: 9999;
      display: inline-flex;
      align-items: center;
      gap: 2px;
      padding: 4px;
      border-radius: 9999px;
      background: rgba(10, 10, 12, 0.86);
      backdrop-filter: blur(16px);
      -webkit-backdrop-filter: blur(16px);
      border: 1px solid rgba(255, 255, 255, 0.12);
      box-shadow: 0 12px 36px rgba(0, 0, 0, 0.7);
      font-family: 'Geist', 'Inter', -apple-system, sans-serif;
    }
    .proto-dock a {
      padding: 6px 13px;
      border-radius: 9999px;
      font-size: 12px;
      font-weight: 500;
      color: #888891;
      text-decoration: none;
      white-space: nowrap;
      transition: color 140ms ease, background 140ms ease;
    }
    .proto-dock a:hover { color: #ffffff; }
    .proto-dock a.active {
      background: #ffffff;
      color: #000000;
    }
  `;
  document.head.appendChild(style);

  const nav = document.createElement('nav');
  nav.className = 'proto-dock';
  nav.setAttribute('aria-label', 'Prototypes');

  PROTOS.forEach((p, idx) => {
    const a = document.createElement('a');
    a.href = p.href;
    a.textContent = p.label;
    if (idx === currentIdx) {
      a.className = 'active';
      a.setAttribute('aria-current', 'page');
    }
    nav.appendChild(a);
  });

  document.body.appendChild(nav);

  window.addEventListener('keydown', (e) => {
    const tag = (e.target && e.target.tagName) || '';
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
    if (e.altKey && e.key === 'ArrowRight') {
      window.location.href = PROTOS[(currentIdx + 1) % PROTOS.length].href;
    } else if (e.altKey && e.key === 'ArrowLeft') {
      window.location.href = PROTOS[(currentIdx - 1 + PROTOS.length) % PROTOS.length].href;
    }
  });
})();
