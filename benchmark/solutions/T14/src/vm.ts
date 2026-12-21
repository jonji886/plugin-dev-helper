const frame = IDP.Miniapp.view.defaultFrame;
frame.mount(IDP.Miniapp.view.mountPoints.main);

export function initExport(): void {
  frame.onMessageReceive((data) => {
    if (!data || typeof data !== 'object') return;
    if (data.type !== 'exportWardrobeJson') return;
    IDP.Custom.Design.Export.getDesignFullJsonUrlAsync({
      toolType: IDP.Custom.Common.ToolType.Wardrobe,
    })
      .then((response) => {
        frame.postMessage({ action: 'exportUrl', url: response.data.url }, '*');
      })
      .catch((error) => {
        frame.postMessage({ action: 'error', message: String(error && error.message) }, '*');
      });
  });
}
