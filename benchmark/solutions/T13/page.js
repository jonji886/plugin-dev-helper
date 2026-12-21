'use strict';

const out = document.getElementById('out');

document.getElementById('btn').addEventListener('click', () => {
  window.parent.postMessage({ type: 'getDesignId' }, '*');
});

window.addEventListener('message', (event) => {
  const data = event.data;
  if (!data || typeof data !== 'object') return;
  if (data.action === 'designId') {
    out.textContent = String(data.value);
  }
});
