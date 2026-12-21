'use strict';

const out = document.getElementById('out');

document.getElementById('btn').addEventListener('click', () => {
  out.textContent = '导出中…';
  window.parent.postMessage({ type: 'exportWardrobeJson' }, '*');
});

window.addEventListener('message', async (event) => {
  const data = event.data;
  if (!data || typeof data !== 'object') return;
  if (data.action === 'error') {
    out.textContent = '导出失败：' + String(data.message);
    return;
  }
  if (data.action !== 'exportUrl' || !data.url) return;
  try {
    const response = await fetch(data.url);
    const text = await response.text();
    out.textContent = text.slice(0, 200);
  } catch (error) {
    out.textContent = '读取失败：' + String(error);
  }
});
