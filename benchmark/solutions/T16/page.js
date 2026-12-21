'use strict';

const out = document.getElementById('out');

document.getElementById('btn').addEventListener('click', () => {
  out.textContent = '读取中…';
  window.parent.postMessage({ type: 'listWardrobeCopies' }, '*');
});

window.addEventListener('message', (event) => {
  const data = event.data;
  if (!data || typeof data !== 'object') return;
  if (data.action === 'wardrobeCopies') {
    out.textContent = data.rows.length
      ? data.rows.map((row) => row.name).join('\n')
      : '当前方案没有定制衣柜副本';
  } else if (data.action === 'fallback') {
    out.textContent = String(data.message);
  }
});
