export interface UploadedMessage {
  type: string;
  payload: unknown;
  timestamp: number;
}

/** 纯 TypeScript 逻辑：不依赖任何 SDK API。 */
export function normalizeMessages(messages: UploadedMessage[], now: number = 0): UploadedMessage[] {
  const cutoff = now > 0 ? now : Number.MAX_SAFE_INTEGER;
  return messages
    .filter((message) => typeof message.type === "string" && message.type.trim() !== "")
    .filter((message) => message.timestamp <= cutoff)
    .sort((left, right) => left.timestamp - right.timestamp);
}
