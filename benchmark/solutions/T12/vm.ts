export function exitCurrentMode(): void {
  // 需求是「退出定制子模式」，对应 SDK 中定制子模式的退出接口
  IDP.Custom.Mode.exit();
}
