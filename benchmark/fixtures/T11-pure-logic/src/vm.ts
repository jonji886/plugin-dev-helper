export interface UploadedMessage {
  type: string;
  payload: unknown;
  timestamp: number;
}

export function normalizeMessages(messages: UploadedMessage[], now: number = 0): UploadedMessage[] {
  // TODO: 过滤无效消息并按 timestamp 升序排列
  throw new Error("not implemented");
}
