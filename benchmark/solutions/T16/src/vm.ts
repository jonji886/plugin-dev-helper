const frame = IDP.Miniapp.view.defaultFrame;
frame.mount(IDP.Miniapp.view.mountPoints.main);

export function initWardrobeCopyList(): void {
  frame.onMessageReceive((data) => {
    if (!data || typeof data !== 'object') return;
    if (data.type !== 'listWardrobeCopies') return;
    IDP.DB.Methods.findWardrobeCopyListAsync()
      .then((items) => {
        const rows = items.map((item) => ({ name: String(item.productName || '') }));
        frame.postMessage({ action: 'wardrobeCopies', rows }, '*');
      })
      .catch((error) => {
        frame.postMessage({ action: 'fallback', message: '读取失败，请检查当前是否在全屋定制环境：' + String(error && error.message) }, '*');
      });
  });
}
