/* Plain copy-to-clipboard buttons for code blocks */
(() => {
  'use strict';

  const blocks = document.querySelectorAll('.docs-content pre');
  blocks.forEach((pre) => {
    const code = pre.querySelector('code');
    if (!code) return;

    const wrap = document.createElement('div');
    wrap.className = 'code-block';
    pre.parentNode.insertBefore(wrap, pre);
    wrap.appendChild(pre);

    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'copy-btn';
    btn.textContent = 'Copy';
    btn.setAttribute('aria-label', 'Copy code');

    let timer = null;
    btn.addEventListener('click', () => {
      const text = code.textContent.replace(/\n$/, '');
      if (!navigator.clipboard || !navigator.clipboard.writeText) return;
      navigator.clipboard.writeText(text).then(() => {
        btn.textContent = 'Copied';
        clearTimeout(timer);
        timer = setTimeout(() => {
          btn.textContent = 'Copy';
        }, 1600);
      }).catch(() => {});
    });

    wrap.appendChild(btn);
  });
})();
