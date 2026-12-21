const frame = IDP.Miniapp.view.defaultFrame;
frame.mount(IDP.Miniapp.view.mountPoints.main);

export function initRoundTrip(): void {
  frame.onMessageReceive((data) => {
    if (!data || typeof data !== 'object') return;
    if (data.type === 'getDesignId') {
      frame.postMessage({ action: 'designId', value: IDP.Design.getDesignId() }, '*');
    }
  });
}
