/** SSE 帧解析器（R10 自 api.ts 逐字迁出，包内共享，不入桶导出）：
 *  consumeSSE = chat 事件协议（SSEHandlers 分发）；_consumeSse = 通用 event/data 回调。
 *  事件到回调的具体映射仍留在各域文件（部分域保留内联循环，逐字不动）。 */
import type { SSEHandlers } from "./types";

/** SSE 帧解析（EventSource 不支持 POST，手写 fetch 流解析；streamChat/resumeChat 共用）。 */
export async function consumeSSE(resp: Response, on: SSEHandlers): Promise<void> {
  const reader = resp.body!.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  let event = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let idx: number;
    while ((idx = buf.indexOf("\n\n")) >= 0) {
      const frame = buf.slice(0, idx);
      buf = buf.slice(idx + 2);
      for (const line of frame.split("\n")) {
        if (line.startsWith("event: ")) event = line.slice(7);
        else if (line.startsWith("data: ") && event) {
          const data = JSON.parse(line.slice(6));
          if (event === "trace") on.trace?.(data);
          else if (event === "guardrail") on.guardrail?.(data);
          else if (event === "retrieval") on.retrieval?.(data);
          else if (event === "delta") on.delta?.(data.text);
          else if (event === "reasoning_delta") on.reasoningDelta?.(data.text);
          else if (event === "meta") on.meta?.(data);
          else if (event === "final") on.final?.(data);
          else if (event === "plan") on.plan?.(data);
          else if (event === "tool_call") on.toolCall?.(data);
          else if (event === "tool_result") on.toolResult?.(data);
          else if (event === "evidence") on.evidence?.(data);
          else if (event === "verifier") on.verifier?.(data);
          else if (event === "artifact") on.artifact?.(data);
          else if (event === "memory_brief") on.memoryBrief?.(data);
          else if (event === "done") on.done?.(data);
        }
      }
      event = "";
    }
  }
}

/** 通用 SSE 消费（event/data 帧 → 回调）。 */
export async function _consumeSse(
  body: ReadableStream<Uint8Array>,
  cb: (event: string, data: any) => void,
): Promise<void> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  let event = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let idx: number;
    while ((idx = buf.indexOf("\n\n")) >= 0) {
      const frame = buf.slice(0, idx);
      buf = buf.slice(idx + 2);
      for (const line of frame.split("\n")) {
        if (line.startsWith("event: ")) event = line.slice(7);
        else if (line.startsWith("data: ") && event) {
          cb(event, JSON.parse(line.slice(6)));
          event = "";
        }
      }
    }
  }
}
