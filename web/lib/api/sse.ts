/** SSE 帧解析器（R10 自 api.ts 逐字迁出，包内共享，不入桶导出）：
 *  consumeSSE = chat 事件协议（SSEHandlers 分发）；_consumeSse = 通用 event/data 回调。
 *  事件到回调的具体映射仍留在各域文件（部分域保留内联循环，逐字不动）。
 *
 *  解析健壮性（2026-12 审查）：① handler 抛错 / 坏 data 行只跳过当前帧（每流告警一次），
 *  不再中断整条流；② EOF 时残留的未以 \n\n 结尾的尾帧照常分发（此前直接丢弃）；
 *  ③ body 为空给出可读错误（此前 resp.body! 抛不透明 TypeError）；
 *  ④ finally 里 cancel 底层 reader——早退/异常都不悬挂连接。 */
import type { SSEHandlers } from "./types";

/** SSE 帧解析（EventSource 不支持 POST，手写 fetch 流解析；streamChat/resumeChat 共用）。 */
export async function consumeSSE(resp: Response, on: SSEHandlers): Promise<void> {
  if (!resp.body) throw new Error(`HTTP ${resp.status}：响应无内容（可能被网关/代理截断）`);
  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  let event = "";
  let warned = false;   // 每条流只告警一次：坏帧跳过不中断，但排查要有痕迹
  const warn = (msg: string) => {
    if (warned) return;
    warned = true;
    console.warn(`[sse] 帧分发失败（已跳过，流继续）：${msg}`);
  };
  // 单帧处理（event: 行 + data: 行 → 回调）。JSON.parse 或 handler 抛错都由调用方捕获。
  const dispatch = (frame: string) => {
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
        else if (event === "cache_hit") on.cacheHit?.(data);
        else if (event === "done") on.done?.(data);
      }
    }
  };
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      let idx: number;
      while ((idx = buf.indexOf("\n\n")) >= 0) {
        const frame = buf.slice(0, idx);
        buf = buf.slice(idx + 2);
        try { dispatch(frame); } catch (e) { warn(e instanceof Error ? e.message : String(e)); }
        event = "";
      }
    }
    buf += decoder.decode();   // 多字节序列收尾 flush
    if (buf.trim()) {          // 尾帧未以 \n\n 结尾即 EOF：照常分发
      try { dispatch(buf); } catch (e) { warn(e instanceof Error ? e.message : String(e)); }
    }
  } finally {
    reader.cancel().catch(() => {});   // 早退/异常也要释放底层流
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
  let warned = false;   // 每条流只告警一次：坏帧跳过不中断，但排查要有痕迹
  const warn = (msg: string) => {
    if (warned) return;
    warned = true;
    console.warn(`[sse] 帧分发失败（已跳过，流继续）：${msg}`);
  };
  const dispatch = (frame: string) => {
    for (const line of frame.split("\n")) {
      if (line.startsWith("event: ")) event = line.slice(7);
      else if (line.startsWith("data: ") && event) {
        cb(event, JSON.parse(line.slice(6)));
        event = "";
      }
    }
  };
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      let idx: number;
      while ((idx = buf.indexOf("\n\n")) >= 0) {
        const frame = buf.slice(0, idx);
        buf = buf.slice(idx + 2);
        try { dispatch(frame); } catch (e) { warn(e instanceof Error ? e.message : String(e)); }
        event = "";
      }
    }
    buf += decoder.decode();   // 多字节序列收尾 flush
    if (buf.trim()) {          // 尾帧未以 \n\n 结尾即 EOF：照常分发
      try { dispatch(buf); } catch (e) { warn(e instanceof Error ? e.message : String(e)); }
    }
  } finally {
    reader.cancel().catch(() => {});   // 早退/异常也要释放底层流
  }
}
